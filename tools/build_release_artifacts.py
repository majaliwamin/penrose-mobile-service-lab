"""Create a version-stamped release artifact checklist with SHA-256 digests.

This tool never commits, tags, pushes or uploads anything. It reads local files,
records their digests, and reports external signing as ``not_configured`` unless
a local administrator has explicitly configured an external hook. No key,
certificate or command value is written into the checklist.
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.config import data_dir
from app.services.pilot.common import build_identity, now_iso
from app.services.pilot.manifest_signing import ManifestSigningService

SOURCE_ARTIFACTS = (
    ".github/workflows/ci.yml",
    "README.md",
    "pyproject.toml",
    "MANIFEST.in",
    "alembic.ini",
    "alembic/versions/005_phase11_security.py",
    "alembic/versions/006_phase14_pilot_release.py",
    "alembic/versions/007_hardening_release_gaps.py",
    "app/__init__.py",
    "app/main.py",
    "app/api/static/index.html",
    "app/core/database.py",
    "app/models/maintenance.py",
    "app/models/pilot.py",
    "app/services/connectivity/toolchain.py",
    "app/services/connectivity/usb_diagnostics.py",
    "app/services/diagnostics/instruments.py",
    "app/services/maintenance/service.py",
    "app/services/pilot/common.py",
    "app/services/pilot/manifest_signing.py",
    "app/services/pilot/pilot_validation_service.py",
    "app/services/pilot/release_readiness_service.py",
    "app/services/pilot/deployment_package_service.py",
    "docs/PHASE11_IMPLEMENTATION.md",
    "docs/PHASE12_DASHBOARD.md",
    "docs/PHASE13_MULTI_TRANSPORT.md",
    "docs/PHASE14_RELEASE_CANDIDATE.md",
    "docs/RELEASE_HARDENING.md",
    "scripts/launch_api.ps1",
    "scripts/launch_api.cmd",
    "scripts/run_tests.ps1",
    "scripts/build_package.ps1",
)


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def code_signing_status(*, sign_requested, artifacts):
    """Report only configuration presence and masked status, never command values."""
    command_configured = bool(os.environ.get("PENROSE_CODE_SIGN_COMMAND"))
    cert_ref = os.environ.get("PENROSE_CODE_SIGN_CERT_REF") or ""
    if not command_configured:
        return {
            "status": "not_configured",
            "method": "external_command_hook",
            "command_configured": False,
            "cert_ref": cert_ref,
            "reason": (
                "No PENROSE_CODE_SIGN_COMMAND is configured. "
                "Set it to a trusted local signing command only when a real certificate is available."
            ),
            "signed_artifacts": [],
        }
    if not sign_requested:
        return {
            "status": "configured_not_applied",
            "method": "external_command_hook",
            "command_configured": True,
            "cert_ref": cert_ref,
            "reason": "External hook is configured; pass --sign to apply it deliberately.",
            "signed_artifacts": [],
        }
    signed = []
    failures = []
    for artifact in artifacts:
        path = ROOT / artifact["path"]
        try:
            completed = subprocess.run(
                os.environ["PENROSE_CODE_SIGN_COMMAND"],
                shell=True,
                cwd=ROOT,
                input=str(path),
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            failures.append(f"{artifact['path']}: {type(exc).__name__}")
            continue
        if completed.returncode == 0:
            signed.append(artifact["path"])
        else:
            failures.append(f"{artifact['path']}: external_hook_failed")
    return {
        "status": "applied" if signed and not failures else ("failed" if failures else "not_applied"),
        "method": "external_command_hook",
        "command_configured": True,
        "cert_ref": cert_ref,
        "signed_artifacts": signed,
        "failures": failures,
        "reason": "Hook output and command values are never stored in this checklist.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=None, help="Checklist output directory")
    parser.add_argument("--dist-dir", default="dist", help="Directory containing built wheels/sdists")
    parser.add_argument("--sign", action="store_true", help="Apply the configured external signing hook")
    args = parser.parse_args(argv)

    output = Path(args.output_dir or (data_dir() / "release_packages" / "build")).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    artifacts = []
    missing = []
    for relative in SOURCE_ARTIFACTS:
        path = ROOT / relative
        if not path.is_file():
            missing.append(relative)
            continue
        artifacts.append({
            "path": relative,
            "sha256": sha256_file(path),
            "size_bytes": path.stat().st_size,
        })

    dist = (ROOT / args.dist_dir).resolve()
    if dist.exists():
        for path in sorted(dist.iterdir()):
            if path.is_file() and path.suffix in {".whl", ".gz", ".zip"}:
                try:
                    relative = path.resolve().relative_to(ROOT).as_posix()
                except ValueError:
                    continue
                artifacts.append({
                    "path": relative,
                    "sha256": sha256_file(path),
                    "size_bytes": path.stat().st_size,
                })

    identity = build_identity()
    signing = ManifestSigningService().status()
    document = {
        "format": "penrose-artifact-checklist-v1",
        "generated_at": now_iso(),
        "generated_by": "tools/build_release_artifacts.py",
        "version": identity["app_version"],
        "release_candidate": identity["release_candidate"],
        "build_id": identity["build_id"],
        "commit_hash": identity["commit_hash"],
        "commit_source": identity["commit_source"],
        "commit_reason": identity["commit_reason"],
        "artifact_count": len(artifacts),
        "missing_sources": missing,
        "external_manifest_signing": {
            "status": signing["status"],
            "algorithm": signing["algorithm"],
            "key_ref": signing["key_ref"],
            "reason": signing["reason"],
        },
        "code_signing": code_signing_status(sign_requested=args.sign, artifacts=artifacts),
        "scheduler_note": (
            "In-process maintenance scheduler only; it stops when the application process exits."
        ),
        "artifacts": artifacts,
    }
    target = output / f"artifact-checklist-{identity['app_version']}.json"
    target.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"artifact checklist: {target}")
    print(f"artifacts: {len(artifacts)}")
    print(f"missing sources: {len(missing)}")
    print(f"external manifest signing: {document['external_manifest_signing']['status']}")
    print(f"code signing: {document['code_signing']['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
