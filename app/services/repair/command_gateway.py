"""Operation-scoped command gateway for controlled repair actions.

This is deliberately separate from the Phase 8 read-only ``SafeCommandRunner``.
It never accepts arbitrary commands and refuses to run unless both the named
operation proof and the explicit modifying-action opt-in are present.
"""

from dataclasses import dataclass

from app.engines.android_diagnostics.commands import CommandRunner
from app.engines.android_diagnostics.engine import is_valid_serial
from app.services.diagnostics.redaction import snippet

from .action_catalog import (
    READ_FASTBOOT_VARS,
    RepairOperationError,
    command_evidence,
    get_operation,
    require_modifying_allowed,
)


@dataclass
class RepairCommandOutcome:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self):
        return self.returncode == 0

    def evidence(self, serial=None):
        return {
            "returncode": self.returncode,
            "stdout": snippet(self.stdout),
            "stderr": snippet(self.stderr),
            "ok": self.ok,
        }


class RepairCommandGateway:
    """Runs only catalog operations after a confirmation proof is supplied."""

    def __init__(self, runner=None, environ=None):
        self.runner = runner or CommandRunner()
        self.environ = environ
        self.invocations: list[dict] = []
        self.preflight_invocations: list[dict] = []

    def available(self, executable):
        try:
            return bool(self.runner.locate(executable))
        except Exception:  # noqa: BLE001 - missing tool is an explicit blocked state
            return False

    def capabilities(self):
        return {
            "adb": self.available("adb"),
            "fastboot": self.available("fastboot"),
        }

    def read_fastboot_var(self, serial, name):
        """Read a narrow Fastboot variable used by preflight only."""
        if name not in READ_FASTBOOT_VARS:
            raise RepairOperationError(f"fastboot variable is not allowlisted: {name}")
        if not is_valid_serial(serial):
            raise RepairOperationError("a valid device serial is required")
        args = ("-s", serial, "getvar:" + name)
        result = self.runner.run("fastboot", list(args), timeout=12)
        line = (result.stdout or "").splitlines()
        first = line[0].strip() if line else ""
        value = first.split(":", 1)[1].strip() if ":" in first else first
        evidence = command_evidence("fastboot", args, serial=serial)
        self.preflight_invocations.append({
            **evidence,
            "variable": name,
            "value": snippet(value),
            "returncode": result.returncode,
        })
        return {
            "variable": name,
            "value": value,
            "raw": snippet(first),
            "returncode": result.returncode,
            "evidence_ref": evidence["digest"],
        }

    def execute(self, operation_id, serial, firmware_path=None, partition=None, proof=None, timeout=None):
        """Execute one catalog operation with an auditable confirmation proof."""
        operation = get_operation(operation_id)
        require_modifying_allowed(self.environ)
        if not isinstance(proof, dict) or not proof.get("confirmed"):
            raise RepairOperationError("an explicit repair confirmation is required")
        if not proof.get("confirmation_id") or not proof.get("digest"):
            raise RepairOperationError("confirmation proof is incomplete")
        args = operation.build_args(serial, firmware_path=firmware_path, partition=partition)
        evidence = command_evidence(operation.executable, args, serial=serial)
        result = self.runner.run(
            operation.executable, list(args), timeout=timeout or operation.timeout
        )
        self.invocations.append({
            **evidence,
            "operation_id": operation.id,
            "confirmation_id": proof.get("confirmation_id"),
            "confirmation_digest": proof.get("digest"),
            "returncode": result.returncode,
            "ok": result.returncode == 0,
        })
        return RepairCommandOutcome(result.returncode, result.stdout, result.stderr)


__all__ = ["RepairCommandGateway", "RepairCommandOutcome"]
