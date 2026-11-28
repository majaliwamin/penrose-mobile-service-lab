import os
import shutil
import subprocess
from dataclasses import dataclass

# Only these executables may be overridden through the environment. Any other
# executable is resolved from PATH (or accepted as an explicit file path).
EXECUTABLE_ENV_VARS = {
    "adb": "ADB_PATH",
    "fastboot": "FASTBOOT_PATH",
}


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class CommandRunner:
    """Run ADB/Fastboot with argument arrays and ``shell=False``.

    No string is ever handed to a shell. Callers supply the executable name
    and a list of arguments; the resolved path is assembled as a list.
    """

    def __init__(self, timeout=12, executable_paths=None):
        self.timeout = timeout
        self.executable_paths = dict(executable_paths or {})

    def set_executable_paths(self, paths=None):
        """Set explicit tool overrides without mutating process environment."""
        self.executable_paths = dict(paths or {})

    def resolve(self, executable):
        """Return ``(path, source, reason)`` without executing anything.

        Explicitly configured paths are authoritative: a missing file is
        reported as unavailable instead of silently falling back to ``PATH``.
        """
        configured = str(self.executable_paths.get(executable) or "").strip()
        if configured:
            if os.path.isfile(configured):
                return configured, "configured", ""
            return None, "configured", "configured path is not a file"

        env_key = EXECUTABLE_ENV_VARS.get(executable)
        if env_key:
            env_value = str(os.environ.get(env_key) or "").strip()
            if env_value:
                if os.path.isfile(env_value):
                    return env_value, "environment", ""
                return None, "environment", f"{env_key} is not a file"

        # An explicit path is useful for tests and bundled SDK layouts.
        if os.path.isfile(executable):
            return executable, "explicit", ""

        found = shutil.which(executable) or shutil.which(executable + ".exe")
        if found:
            return found, "path", ""
        return None, "unavailable", "executable was not found"

    def locate(self, executable):
        path, _, _ = self.resolve(executable)
        return path

    def run(self, executable, args, timeout=None, input_text=None):
        path = self.locate(executable)
        if not path:
            return CommandResult(127, "", executable + " was not found")

        arguments = [str(arg) for arg in args]
        effective_timeout = timeout or self.timeout
        options = {
            "capture_output": True,
            "text": True,
            "errors": "replace",
            "timeout": effective_timeout,
            "shell": False,
        }
        if input_text is not None:
            # Pairing codes are supplied on stdin, never as command arguments.
            options["input"] = str(input_text)
        try:
            result = subprocess.run([path, *arguments], check=False, **options)
            return CommandResult(result.returncode, result.stdout, result.stderr)
        except subprocess.TimeoutExpired:
            return CommandResult(124, "", executable + " timed out")
        except OSError as exc:
            return CommandResult(126, "", str(exc))
