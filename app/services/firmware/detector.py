"""Automatic firmware package format detection."""

import tarfile
import zipfile
from pathlib import Path

from app.models.firmware import FirmwareFormat
from app.services.firmware.archive_utils import normalise_member_name
from app.services.firmware.schemas import FormatIdentification

PARTITION_IMAGES = {
    "boot.img", "recovery.img", "vendor.img", "system.img", "super.img",
    "dtbo.img", "vbmeta.img", "userdata.img", "cache.img", "metadata.img",
    "product.img", "odm.img", "vendor_boot.img", "init_boot.img", "system_ext.img",
}
SPARSE_MAGIC = bytes.fromhex("3aff26ed")


class FirmwareFormatDetector:
    """Detect package format from extension, magic bytes and archive contents."""

    def detect(self, path):
        path = Path(path)
        name = path.name.lower()
        suffix = "".join(path.suffixes[-2:]).lower() if path.suffix.lower() == ".md5" else path.suffix.lower()
        head = self._read_head(path)
        reasons = []

        if name.endswith(".tar.md5"):
            return FormatIdentification(
                format=FirmwareFormat.TAR_MD5, confidence="high",
                reasons=["filename ends with .tar.md5"], extension=".tar.md5",
                magic=self._magic_label(head),
            )

        if "payload.bin" in name:
            return FormatIdentification(
                format=FirmwareFormat.PAYLOAD_BIN, confidence="high",
                reasons=["filename is payload.bin"], extension=".bin",
                magic=self._magic_label(head),
            )

        if head.startswith(SPARSE_MAGIC):
            return FormatIdentification(
                format=FirmwareFormat.SPARSE_IMG, confidence="high",
                reasons=["Android sparse image magic 0xed26ff3a"], extension=suffix,
                magic="sparse",
            )

        if name in PARTITION_IMAGES:
            return FormatIdentification(
                format=FirmwareFormat.PARTITION_IMAGE, confidence="high",
                reasons=[f"recognised partition image name: {name}"],
                extension=path.suffix.lower(), magic=self._magic_label(head),
                partition_role=name[:-4],
            )

        if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
            reasons.append("ZIP magic bytes")
            fmt = FirmwareFormat.ZIP
            if suffix in (".zip", ".ota", ".bin"):
                reasons.append(f"extension {suffix}")
            try:
                entries = [normalise_member_name(info.filename).lower() for info in zipfile.ZipFile(path).infolist()]
                if "payload.bin" in entries or any("update-binary" in entry for entry in entries):
                    fmt = FirmwareFormat.OTA
                    reasons.append("archive contains OTA payload/update-binary")
            except (OSError, zipfile.BadZipFile):
                reasons.append("archive could not be opened; format based on magic only")
            return FormatIdentification(
                format=fmt, confidence="high" if fmt == FirmwareFormat.OTA else "medium",
                reasons=reasons, extension=suffix, magic="zip",
            )

        if head[257:262] == b"ustar":
            reasons.append("TAR ustar magic bytes")
            fmt = FirmwareFormat.TAR
            try:
                with tarfile.open(path, "r:*") as archive:
                    names = [normalise_member_name(member.name).lower() for member in archive.getmembers()]
                if any(name.endswith(".img.md5") for name in names) or any(
                    name.startswith(("ap_", "bl_", "cp_", "csc_", "home_")) for name in names
                ):
                    fmt = FirmwareFormat.SAMSUNG
                    reasons.append("Samsung AP/BL/CP/CSC or .img.md5 members")
            except (OSError, tarfile.TarError):
                reasons.append("archive could not be opened; format based on magic only")
            if suffix == ".tar.md5":
                fmt = FirmwareFormat.TAR_MD5
            return FormatIdentification(
                format=fmt, confidence="high", reasons=reasons,
                extension=suffix, magic="tar",
            )

        if head.startswith(b"\x1f\x8b"):
            reasons.append("gzip magic bytes")
            fmt = FirmwareFormat.GZ
            if suffix in (".tgz", ".tar.gz") or name.endswith(".tar.gz"):
                fmt = FirmwareFormat.TGZ
                reasons.append("extension indicates tar+gzip")
            return FormatIdentification(
                format=fmt, confidence="medium", reasons=reasons,
                extension=suffix, magic="gzip",
            )

        if suffix == ".tar" or name.endswith(".tar"):
            return FormatIdentification(
                format=FirmwareFormat.TAR, confidence="medium",
                reasons=["extension .tar (magic not confirmed)"], extension=suffix,
                magic=self._magic_label(head),
            )

        if suffix == ".img" or name.endswith(".img"):
            return FormatIdentification(
                format=FirmwareFormat.IMG, confidence="medium",
                reasons=["extension .img; no sparse magic"], extension=suffix,
                magic=self._magic_label(head),
            )

        if suffix == ".gz":
            return FormatIdentification(
                format=FirmwareFormat.GZ, confidence="low",
                reasons=["extension .gz; magic not confirmed"], extension=suffix,
                magic=self._magic_label(head),
            )

        if name.endswith(".md5"):
            return FormatIdentification(
                format=FirmwareFormat.TAR_MD5, confidence="low",
                reasons=[".md5 sidecar or checksum file"], extension=suffix,
                magic=self._magic_label(head),
            )

        return FormatIdentification(
            format=FirmwareFormat.UNSUPPORTED, confidence="low",
            reasons=["no known magic, extension or archive member matched"],
            extension=suffix, magic=self._magic_label(head),
        )

    @staticmethod
    def _read_head(path, size=512):
        try:
            with open(path, "rb") as handle:
                return handle.read(size)
        except OSError:
            return b""

    @staticmethod
    def _magic_label(head):
        if head.startswith(b"PK\x03\x04"):
            return "zip"
        if head[257:262] == b"ustar":
            return "tar"
        if head.startswith(b"\x1f\x8b"):
            return "gzip"
        if head.startswith(SPARSE_MAGIC):
            return "sparse"
        return None
