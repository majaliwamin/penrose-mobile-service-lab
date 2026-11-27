"""Conservative firmware metadata extraction.

Every extracted value has a source recorded. Filename-derived values are
candidates unless corroborated by embedded build properties; the UI must not
present them as verified device facts.
"""

import re
import tarfile
import zipfile
from pathlib import Path

from app.engines.android_diagnostics.engine import chipset_hint, parse_properties
from app.models.firmware import FirmwareFormat
from app.services.firmware.archive_utils import (
    is_unsafe_member,
    normalise_member_name,
)
from app.services.firmware.schemas import FirmwareMetadata

MANUFACTURERS = {
    "samsung": "Samsung", "sec": "Samsung",
    "tecno": "Tecno", "infinix": "Infinix",
    "xiaomi": "Xiaomi", "mi": "Xiaomi", "redmi": "Redmi", "poco": "Redmi", "po co": "Redmi",
    "oppo": "Oppo", "realme": "Oppo", "oneplus": "Oppo",
    "vivo": "Vivo", "iqoo": "Vivo",
}

REGIONS = {
    "global", "gl", "cn", "china", "eu", "eea", "in", "india", "id", "tr", "xx", "oxa",
    "sea", "ru", "br", "tw", "hk", "us", "ca", "za", "ng", "ke", "mx", "fr", "de",
}

MODEL_PATTERNS = [
    # Samsung filenames concatenate model + bootloader/build codes, so a
    # trailing word boundary would prevent a match (SM-A125FXXU3...).
    re.compile(r"\bSM-[A-Z][0-9]{3}[A-Z]"),
    re.compile(r"\bGT-[A-Z0-9]{4,8}\b", re.IGNORECASE),
    re.compile(r"\b(?:CPH|RMX|PGFM|MTD|PGT|V|PD)[A-Z0-9]{3,10}\b", re.IGNORECASE),
    re.compile(r"\bM[0-9]{4}[A-Z0-9]{3,6}\b", re.IGNORECASE),
    re.compile(r"\b[0-9]{6,9}[A-Z]{2,4}[A-Z0-9]{0,4}\b", re.IGNORECASE),
    re.compile(r"\b(?!(?:MT|SM|CPH|RMX|PGFM))[A-Z]{2}[0-9]{1,2}[A-Z]?\b", re.IGNORECASE),
    re.compile(r"\b[A-Z]{2}[0-9][A-Z0-9]{2,6}\b"),
]

CODENAME_HINTS = re.compile(r"(?:codename|device)[-_ ]+([a-z0-9_]{3,20})", re.IGNORECASE)
ANDROID_RE = re.compile(r"(?:android|androidos|os|a)[-_ ]?v?(\d{1,2})(?:\b|[-_.])", re.IGNORECASE)
PATCH_RE = re.compile(r"\b(20\d{2}-\d{2}(?:-\d{2})?)\b")
DATE_RE = re.compile(r"\b(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})\b")
BUILD_RE = re.compile(r"(?:build[-_ ]?(?:number|id|no)?[-_ ]?)([A-Z0-9]{4,24})", re.IGNORECASE)
REV_RE = re.compile(r"(?:rev(?:ision)?|hw)[-_ ]?([A-Za-z0-9]{1,8})", re.IGNORECASE)
CHIPSET_RE = re.compile(
    r"\b(?:mt\d{3,5}|dimensity\d{3,5}|sm\d{3,5}|sdm\d{3,5}|msm\d{3,5}|"
    r"exynos\d{3,5}|s5e\d{3,5}|tensor(?:\s*g\d)?|gs101|snapdragon\s*\d{3,5})\b",
    re.IGNORECASE,
)


class FirmwareMetadataExtractor:
    def extract(self, path, identification=None, integrity=None):
        path = Path(path)
        meta = FirmwareMetadata()
        filename = path.name
        meta.sources.append("filename")
        self._from_filename(filename, meta)

        fmt = identification.format if identification else None
        if fmt in (FirmwareFormat.ZIP, FirmwareFormat.OTA, FirmwareFormat.TAR,
                   FirmwareFormat.TAR_MD5, FirmwareFormat.SAMSUNG, FirmwareFormat.TGZ):
            self._from_archive(path, meta)

        if any("chipset" in source for source in meta.sources) and meta.chipset_model is None:
            pass
        if not meta.chipset_model:
            self._chipset_from_text(filename, meta)
        return meta

    def _from_filename(self, filename, meta):
        lower = filename.lower()
        for token, canonical in MANUFACTURERS.items():
            if re.search(rf"(?<![a-z]){re.escape(token)}(?![a-z])", lower):
                self._set(meta, "manufacturer", canonical)
                meta.candidates.setdefault("manufacturer", [])
                if canonical not in meta.candidates["manufacturer"]:
                    meta.candidates["manufacturer"].append(canonical)
        if meta.manufacturer is None and re.search(r"\bSM-[A-Z]\d{3}", filename, re.IGNORECASE):
            self._set(meta, "manufacturer", "Samsung")

        for regex in MODEL_PATTERNS:
            match = regex.search(filename)
            if match:
                value = match.group(0).upper()
                self._set(meta, "exact_model", value)
                meta.candidates.setdefault("exact_model", [])
                if value not in meta.candidates["exact_model"]:
                    meta.candidates["exact_model"].append(value)
                break

        codename = CODENAME_HINTS.search(filename)
        if codename:
            self._set(meta, "codename", codename.group(1).lower())

        android = ANDROID_RE.search(filename)
        if android:
            self._set(meta, "android_version", android.group(1))

        patch = PATCH_RE.search(filename)
        if patch:
            self._set(meta, "security_patch_level", patch.group(1))

        date_match = DATE_RE.search(filename)
        if date_match:
            year, month, day = date_match.groups()
            self._set(meta, "release_date", f"{year}-{month}-{day}")

        build = BUILD_RE.search(filename)
        if not build:
            build = re.search(r"[A-Z]{3}\d[A-Z0-9]{4,8}", filename)
        if build:
            self._set(meta, "build_number", (build.group(1) if build.lastindex else build.group(0)).upper())

        revision = REV_RE.search(filename)
        if revision:
            self._set(meta, "hardware_revision", revision.group(1).upper())

        tokens = set(re.split(r"[^A-Za-z0-9]+", lower))
        for region in sorted(tokens & REGIONS):
            self._set(meta, "region", region.upper())
            break

        self._chipset_from_text(filename, meta)

    def _chipset_from_text(self, text, meta):
        match = CHIPSET_RE.search(text)
        if not match:
            return
        token = match.group(0).strip().lower()
        props = {"ro.hardware": token, "ro.board.platform": token, "ro.soc.model": token}
        hint = chipset_hint(props)
        if not hint:
            return
        meta.chipset_manufacturer = hint.split(" ")[0]
        self._set(meta, "chipset_model", token.upper())
        if "filename" not in meta.sources or "filename:chipset" not in meta.sources:
            meta.sources.append("filename:chipset")

    def _from_archive(self, path, meta):
        try:
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    names = [normalise_member_name(info.filename) for info in archive.infolist()]
                    meta.sources.append("zip listing")
                    self._from_names(names, meta)
                    for wanted in ("build.prop", "payload_properties.txt"):
                        text = self._read_named_zip_text(archive, wanted)
                        if text:
                            self._from_properties_text(text, meta, f"zip:{wanted}")
            elif tarfile.is_tarfile(path):
                with tarfile.open(path, "r:*") as archive:
                    members = archive.getmembers()
                    names = [normalise_member_name(m.name) for m in members]
                    meta.sources.append("tar listing")
                    self._from_names(names, meta)
                    for wanted in ("build.prop", "payload_properties.txt"):
                        text = self._read_named_tar_text(archive, wanted)
                        if text:
                            self._from_properties_text(text, meta, f"tar:{wanted}")
        except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
            meta.notes.append(f"archive metadata unavailable: {exc}")

    def _from_names(self, names, meta):
        for name in names:
            if is_unsafe_member(name):
                meta.notes.append(f"ignored unsafe archive member: {name}")
        if not meta.codename:
            for name in names:
                match = CODENAME_HINTS.search(name)
                if match:
                    self._set(meta, "codename", match.group(1).lower())
                    break
        self._chipset_from_text(" ".join(names), meta)

    @staticmethod
    def _read_named_zip_text(archive, suffix):
        for info in archive.infolist():
            name = normalise_member_name(info.filename)
            if is_unsafe_member(name) or not name.lower().endswith(suffix.lower()):
                continue
            if info.file_size > 1024 * 1024:
                return None
            with archive.open(info) as handle:
                return handle.read(1024 * 1024).decode("utf-8", errors="replace")
        return None

    @staticmethod
    def _read_named_tar_text(archive, suffix):
        for member in archive.getmembers():
            name = normalise_member_name(member.name)
            if not member.isfile() or is_unsafe_member(name) or not name.lower().endswith(suffix.lower()):
                continue
            if member.size > 1024 * 1024:
                return None
            handle = archive.extractfile(member)
            if handle is None:
                continue
            with handle:
                return handle.read(1024 * 1024).decode("utf-8", errors="replace")
        return None

    def _from_properties_text(self, text, meta, source):
        mapping = parse_properties(text)
        props = {
            "ro.product.manufacturer": mapping.get("ro.product.manufacturer"),
            "ro.product.model": mapping.get("ro.product.model"),
            "ro.product.device": mapping.get("ro.product.device"),
            "ro.build.version.release": mapping.get("ro.build.version.release"),
            "ro.build.version.security_patch": mapping.get("ro.build.version.security_patch"),
            "ro.build.fingerprint": mapping.get("ro.build.fingerprint"),
            "ro.build.display.id": mapping.get("ro.build.display.id"),
            "ro.hardware": mapping.get("ro.hardware"),
            "ro.board.platform": mapping.get("ro.board.platform"),
            "ro.soc.model": mapping.get("ro.soc.model"),
        }
        mapping.update(props)
        for value in props.values():
            if value:
                meta.sources.append(source)
                break

        manufacturer = mapping.get("ro.product.manufacturer")
        if manufacturer:
            canonical = MANUFACTURERS.get(manufacturer.strip().lower(), manufacturer.strip())
            self._set(meta, "manufacturer", canonical)
        self._set(meta, "exact_model", mapping.get("ro.product.model"))
        self._set(meta, "codename", mapping.get("ro.product.device"))
        self._set(meta, "android_version", mapping.get("ro.build.version.release"))
        self._set(meta, "security_patch_level", mapping.get("ro.build.version.security_patch"))
        self._set(meta, "build_fingerprint", mapping.get("ro.build.fingerprint"))
        self._set(meta, "build_number", mapping.get("ro.build.display.id"))
        hint = chipset_hint(mapping)
        if hint:
            meta.chipset_manufacturer = hint.split(" ")[0]
        self._chipset_from_text(" ".join(str(value) for value in mapping.values() if value), meta)

    @staticmethod
    def _set(meta, field, value):
        if value and getattr(meta, field) is None:
            setattr(meta, field, str(value).strip())
