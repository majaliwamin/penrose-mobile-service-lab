"""Shared, read-only archive inspection helpers with safety checks."""

import re
import tarfile
import zipfile
from pathlib import PurePosixPath

from app.core.config import MAX_ARCHIVE_ENTRIES

_DRIVE = re.compile(r"^[A-Za-z]:")


def normalise_member_name(name: str) -> str:
    return str(name).replace("\\", "/")


def is_unsafe_member(name: str) -> bool:
    """Return True for path traversal, absolute paths and Windows drive paths."""
    if not name or "\x00" in name:
        return True
    value = normalise_member_name(name)
    if value.startswith("/") or _DRIVE.match(value):
        return True
    parts = PurePosixPath(value).parts
    return any(part == ".." for part in parts)


def zip_entries(path):
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ARCHIVE_ENTRIES:
            raise ValueError(f"archive has {len(infos)} entries (limit {MAX_ARCHIVE_ENTRIES})")
        return infos


def tar_entries(path):
    with tarfile.open(path, "r:*") as archive:
        members = archive.getmembers()
        if len(members) > MAX_ARCHIVE_ENTRIES:
            raise ValueError(f"archive has {len(members)} members (limit {MAX_ARCHIVE_ENTRIES})")
        return members


def safe_member_names(names):
    return [normalise_member_name(name) for name in names if not is_unsafe_member(name)]


def read_zip_text(archive: zipfile.ZipFile, suffix: str, max_bytes=1024 * 1024):
    for info in archive.infolist():
        name = normalise_member_name(info.filename)
        if is_unsafe_member(name) or not name.lower().endswith(suffix):
            continue
        if info.file_size > max_bytes:
            return None
        with archive.open(info) as handle:
            return handle.read(max_bytes).decode("utf-8", errors="replace")
    return None


def read_tar_text(archive: tarfile.TarFile, suffix: str, max_bytes=1024 * 1024):
    for member in archive.getmembers():
        name = normalise_member_name(member.name)
        if not member.isfile() or is_unsafe_member(name) or not name.lower().endswith(suffix):
            continue
        if member.size > max_bytes:
            return None
        handle = archive.extractfile(member)
        if handle is None:
            continue
        with handle:
            return handle.read(max_bytes).decode("utf-8", errors="replace")
    return None


def list_path(path) -> list[str]:
    return [str(path)]
