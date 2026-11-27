"""Firmware hashing, archive validation and safe extraction.

Important: calculating a hash only proves that bytes were read consistently.
It does NOT prove authenticity. A hash is compared to a trusted reference only
when the caller supplies one, and cryptographic signature verification is
reported separately (and is unavailable unless an OEM signature is supplied).
"""

import gzip
import hashlib
import re
import struct
import tarfile
import zipfile
from pathlib import Path

from app.core.config import (
    HASH_CHUNK_SIZE,
    MAX_ARCHIVE_ENTRIES,
    MAX_COMPRESSION_RATIO,
    MAX_GZ_OUTPUT_BYTES,
    MAX_SINGLE_ENTRY_BYTES,
    MAX_TOTAL_EXTRACT_BYTES,
)
from app.models.firmware import ArchiveStatus, FirmwareFormat, SignatureStatus
from app.services.firmware.archive_utils import (
    is_unsafe_member,
    normalise_member_name,
    tar_entries,
    zip_entries,
)
from app.services.firmware.schemas import IntegrityResult

SPARSE_MAGIC = bytes.fromhex("3aff26ed")
SPARSE_HEADER = struct.Struct("<IHHIIII")
SPARSE_CHUNK = struct.Struct("<III")
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4
MD5_TAIL = re.compile(rb"([0-9a-fA-F]{32})\s+\S*\s*$")


class FirmwareIntegrityEngine:
    def compute_hashes(self, path):
        sha = hashlib.sha256()
        md5 = hashlib.md5()
        size = 0
        with open(path, "rb") as handle:
            while chunk := handle.read(HASH_CHUNK_SIZE):
                sha.update(chunk)
                md5.update(chunk)
                size += len(chunk)
        return sha.hexdigest(), md5.hexdigest(), size

    def inspect(self, path, identification=None, expected_sha256=None):
        path = Path(path)
        result = IntegrityResult()
        sha256, md5, size = self.compute_hashes(path)
        result.sha256 = sha256
        result.md5 = md5
        result.file_size = size
        result.hash_calculated = True
        result.signature_status = SignatureStatus.UNAVAILABLE
        result.signature_verified = None
        result.notes.append(
            "SHA-256 was calculated for integrity comparison only; it does not prove authenticity."
        )
        result.notes.append(
            "Cryptographic signature verification is unavailable without OEM signature metadata."
        )
        if expected_sha256:
            result.hash_matched_reference = sha256.lower() == expected_sha256.strip().lower()
            result.add_check(
                "trusted hash reference",
                result.hash_matched_reference,
                "SHA-256 matched the supplied reference." if result.hash_matched_reference
                else "SHA-256 did not match the supplied reference.",
            )

        fmt = identification.format if identification else None
        try:
            if fmt in (FirmwareFormat.ZIP, FirmwareFormat.OTA):
                self._inspect_zip(path, result)
            elif fmt in (FirmwareFormat.TAR, FirmwareFormat.TAR_MD5, FirmwareFormat.SAMSUNG):
                self._inspect_tar(path, result)
            elif fmt in (FirmwareFormat.GZ, FirmwareFormat.TGZ):
                self._inspect_gzip(path, result)
            elif fmt == FirmwareFormat.SPARSE_IMG:
                self._inspect_sparse(path, result)
            elif fmt == FirmwareFormat.PAYLOAD_BIN:
                result.add_check(
                    "payload.bin structure", True,
                    "File is present; full payload parsing requires an optional external utility.",
                )
                result.notes.append(
                    "payload.bin contents were not enumerated; install payload-dumper-go for extraction support."
                )
            elif fmt in (FirmwareFormat.IMG, FirmwareFormat.PARTITION_IMAGE):
                self._inspect_raw_image(path, result)
            else:
                result.archive_status = ArchiveStatus.UNSUPPORTED
                result.add_check("format", False, "Unsupported firmware format; no structural validation performed.")
        except Exception as exc:  # noqa: BLE001 - inspection must never crash the UI
            if result.archive_status == ArchiveStatus.NOT_CHECKED:
                result.archive_status = ArchiveStatus.INVALID
            result.add_check("structural inspection", False, f"{type(exc).__name__}: {exc}")
        return result

    def _inspect_zip(self, path, result):
        try:
            infos = zip_entries(path)
        except (OSError, zipfile.BadZipFile, ValueError) as exc:
            if self._looks_truncated(path, b"PK\x05\x06"):
                result.archive_status = ArchiveStatus.INCOMPLETE
                detail = "ZIP central directory missing; download may be incomplete."
            else:
                result.archive_status = ArchiveStatus.INVALID
                detail = "ZIP archive could not be opened."
            result.add_check("zip archive", False, f"{detail} ({exc})")
            return

        total = 0
        unsafe = []
        partitions = []
        for info in infos:
            name = normalise_member_name(info.filename)
            if is_unsafe_member(name):
                unsafe.append(name)
            if info.file_size > MAX_SINGLE_ENTRY_BYTES:
                result.archive_status = ArchiveStatus.INVALID
                result.add_check("entry size limit", False, f"{name} exceeds the per-entry limit")
                return
            total += info.compress_size
            if info.compress_size and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                result.archive_status = ArchiveStatus.INVALID
                result.add_check("compression ratio", False, f"{name} has a suspicious compression ratio")
                return
            lower = name.lower()
            if lower.endswith(".img") or ".img." in lower:
                partitions.append(name)

        if unsafe:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("path traversal", False, f"unsafe member paths: {', '.join(unsafe[:5])}")
            return
        if len(infos) > MAX_ARCHIVE_ENTRIES or total > MAX_TOTAL_EXTRACT_BYTES:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("archive limits", False, "entry count or compressed size exceeds configured limits")
            return

        result.contents = [normalise_member_name(info.filename) for info in infos[:2000]]
        result.partitions = partitions[:500]
        with zipfile.ZipFile(path) as archive:
            bad = archive.testzip()
        if bad:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("zip CRC", False, f"CRC failure in {bad}")
        else:
            result.archive_status = ArchiveStatus.VALID
            result.add_check("zip CRC", True, "all entries passed CRC validation")

    def _inspect_tar(self, path, result):
        try:
            members = tar_entries(path)
        except (OSError, tarfile.TarError, ValueError) as exc:
            result.archive_status = (
                ArchiveStatus.INCOMPLETE if path.stat().st_size < 1024 else ArchiveStatus.INVALID
            )
            result.add_check("tar archive", False, f"tar could not be read: {exc}")
            return

        unsafe = []
        total = 0
        partitions = []
        for member in members:
            name = normalise_member_name(member.name)
            if is_unsafe_member(name) or member.issym() or member.islnk() or member.isdev():
                unsafe.append(name)
            if member.size > MAX_SINGLE_ENTRY_BYTES:
                result.archive_status = ArchiveStatus.INVALID
                result.add_check("entry size limit", False, f"{name} exceeds the per-entry limit")
                return
            total += member.size
            lower = name.lower()
            if lower.endswith(".img") or ".img." in lower:
                partitions.append(name)

        if unsafe:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("path traversal / links", False, f"unsafe members: {', '.join(unsafe[:5])}")
            return
        if total > MAX_TOTAL_EXTRACT_BYTES:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("archive limits", False, "uncompressed size exceeds configured limit")
            return

        result.contents = [normalise_member_name(m.name) for m in members[:2000]]
        result.partitions = partitions[:500]
        result.archive_status = ArchiveStatus.VALID
        result.add_check("tar structure", True, f"{len(members)} members read successfully")

        if path.name.lower().endswith(".tar.md5"):
            self._verify_tar_md5(path, result)

    def _verify_tar_md5(self, path, result):
        size = path.stat().st_size
        tail_len = min(4096, size)
        with open(path, "rb") as handle:
            handle.seek(size - tail_len)
            tail = handle.read(tail_len)
        match = MD5_TAIL.search(tail)
        if not match:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("embedded MD5", False, "no MD5 checksum line found in .tar.md5")
            return
        md5_start = size - tail_len + match.start()
        digest = hashlib.md5()
        remaining = md5_start
        with open(path, "rb") as handle:
            while remaining and (chunk := handle.read(min(HASH_CHUNK_SIZE, remaining))):
                digest.update(chunk)
                remaining -= len(chunk)
        expected = match.group(1).decode("ascii").lower()
        ok = digest.hexdigest() == expected
        result.add_check(
            "embedded MD5", ok,
            "tar payload matched the embedded MD5." if ok else "tar payload did not match the embedded MD5.",
        )
        if not ok:
            result.archive_status = ArchiveStatus.INVALID

    def _inspect_gzip(self, path, result):
        written = 0
        try:
            with gzip.open(path, "rb") as handle:
                while chunk := handle.read(HASH_CHUNK_SIZE):
                    written += len(chunk)
                    if written > MAX_GZ_OUTPUT_BYTES:
                        result.archive_status = ArchiveStatus.INVALID
                        result.add_check("decompression limit", False, "gzip output exceeds configured limit")
                        return
        except EOFError:
            result.archive_status = ArchiveStatus.INCOMPLETE
            result.add_check("gzip stream", False, "gzip stream is truncated")
            return
        except (OSError, gzip.BadGzipFile) as exc:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("gzip stream", False, f"gzip stream invalid: {exc}")
            return
        result.archive_status = ArchiveStatus.VALID
        result.add_check("gzip CRC", True, f"decompressed {written} bytes with valid CRC")

    def _inspect_sparse(self, path, result):
        size = path.stat().st_size
        with open(path, "rb") as handle:
            header = handle.read(SPARSE_HEADER.size)
        if len(header) < SPARSE_HEADER.size:
            result.archive_status = ArchiveStatus.INCOMPLETE
            result.add_check("sparse header", False, "header is truncated")
            return
        magic, _major, _minor, file_blocks, blocks, chunk_count, _crc = SPARSE_HEADER.unpack(header)
        if magic != int.from_bytes(SPARSE_MAGIC, "little"):
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("sparse header", False, "invalid sparse magic")
            return
        offset = SPARSE_HEADER.size
        sector_total = 0
        with open(path, "rb") as handle:
            handle.seek(offset)
            for index in range(min(chunk_count, MAX_ARCHIVE_ENTRIES)):
                raw = handle.read(SPARSE_CHUNK.size)
                if len(raw) < SPARSE_CHUNK.size:
                    result.archive_status = ArchiveStatus.INCOMPLETE
                    result.add_check("sparse chunks", False, f"chunk {index} header is truncated")
                    return
                _kind, sectors, total_size = SPARSE_CHUNK.unpack(raw)
                if total_size < SPARSE_CHUNK.size or offset + total_size > size:
                    result.archive_status = ArchiveStatus.INCOMPLETE
                    result.add_check("sparse chunks", False, f"chunk {index} extends beyond end of file")
                    return
                sector_total += sectors
                offset += total_size
                handle.seek(offset)
        if sector_total != blocks:
            result.archive_status = ArchiveStatus.INVALID
            result.add_check("sparse block count", False, f"chunks describe {sector_total} sectors, header declares {blocks}")
            return
        result.archive_status = ArchiveStatus.VALID
        result.add_check(
            "sparse structure", True,
            f"{chunk_count} chunks, {blocks} sectors, unpacked size {file_blocks * 4096} bytes",
        )

    def _inspect_raw_image(self, path, result):
        with open(path, "rb") as handle:
            head = handle.read(4096)
        if head[0:4] == SPARSE_MAGIC:
            self._inspect_sparse(path, result)
            return
        if len(head) < 4096:
            result.archive_status = ArchiveStatus.INCOMPLETE
            result.add_check("image size", False, "image is smaller than 4096 bytes")
            return
        magic = None
        if head[0x438:0x43A] == b"\x53\xef":
            magic = "ext4"
        elif head[0:2] == b"\xe2\xf5":
            magic = "erofs"
        elif head[0:4] == b"\xf2\xf5\x10\x19":
            magic = "f2fs"
        if magic:
            result.archive_status = ArchiveStatus.VALID
            result.add_check("filesystem magic", True, f"recognised {magic} superblock")
        else:
            result.archive_status = ArchiveStatus.NOT_CHECKED
            result.add_check("filesystem magic", False, "raw image filesystem type not recognised; no structural proof")

    @staticmethod
    def _looks_truncated(path, end_marker):
        size = path.stat().st_size
        tail_len = min(65_536, size)
        with open(path, "rb") as handle:
            handle.seek(size - tail_len)
            tail = handle.read(tail_len)
        return end_marker not in tail


def safe_extract(path, destination, *, max_total=None, max_single=None, max_entries=None):
    """Extract an archive to a fresh directory after strict safety validation."""
    path = Path(path)
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    max_total = max_total or MAX_TOTAL_EXTRACT_BYTES
    max_single = max_single or MAX_SINGLE_ENTRY_BYTES
    max_entries = max_entries or MAX_ARCHIVE_ENTRIES

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > max_entries:
                raise ValueError("too many archive entries")
            total = sum(info.file_size for info in infos)
            if total > max_total or any(info.file_size > max_single for info in infos):
                raise ValueError("extraction size limit exceeded")
            for info in infos:
                name = normalise_member_name(info.filename)
                if is_unsafe_member(name):
                    raise ValueError(f"unsafe archive path: {name}")
                target = (destination / name).resolve()
                if not target.is_relative_to(destination):
                    raise ValueError(f"archive path escapes destination: {name}")
            archive.extractall(destination)
        return destination

    if tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as archive:
            members = archive.getmembers()
            if len(members) > max_entries:
                raise ValueError("too many archive members")
            total = sum(member.size for member in members if member.isfile())
            if total > max_total or any(m.size > max_single for m in members):
                raise ValueError("extraction size limit exceeded")
            for member in members:
                name = normalise_member_name(member.name)
                if is_unsafe_member(name) or member.issym() or member.islnk() or member.isdev():
                    raise ValueError(f"unsafe tar member: {name}")
                target = (destination / name).resolve()
                if not target.is_relative_to(destination):
                    raise ValueError(f"tar path escapes destination: {name}")
            archive.extractall(destination, filter="data")
        return destination

    if path.name.lower().endswith(".gz") and not path.name.lower().endswith(".tar.gz"):
        output = destination / (path.stem or "decompressed")
        written = 0
        with gzip.open(path, "rb") as source, open(output, "wb") as target:
            while chunk := source.read(HASH_CHUNK_SIZE):
                written += len(chunk)
                if written > min(max_total, max_single):
                    raise ValueError("decompression limit exceeded")
                target.write(chunk)
        return destination

    raise ValueError("unsupported archive format for safe extraction")
