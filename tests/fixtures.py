"""Synthetic firmware fixtures — no real firmware or physical devices."""

import io
import struct
import tarfile
import zipfile


def make_zip(path, entries):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return path


def make_tar(path, entries):
    with tarfile.open(path, "w") as archive:
        for name, content in entries.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return path


def make_sparse(path, blocks=8, chunk_type=0xCAC3):
    header = struct.pack("<IHHIIII", 0xED26FF3A, 1, 0, blocks, blocks, 1, 0)
    chunk = struct.pack("<III", chunk_type, blocks, 12)
    path.write_bytes(header + chunk)
    return path


def make_payload(path):
    path.write_bytes(b"\x00\x01payload-header-synthetic")
    return path
