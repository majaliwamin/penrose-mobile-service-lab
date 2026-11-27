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

    def __init__(self, timeout=12):
        self.timeout = timeout

    def locate(self, executable):
        env_key = EXECUTABLE_ENV_VARS.get(executable)
        if env_key:
            configured = os.environ.get(env_key)
            if configured and os.path.isfile(configured):
                return configured

        # An explicit path is useful for tests and bundled SDK layouts.
        if os.path.isfile(executable):
            return executable

        return shutil.which(executable) or shutil.which(executable + ".exe")

    def run(self, executable, args, timeout=None):
        path = self.locate(executable)
        if not path:
            return CommandResult(127, "", executable + " was not found")

        arguments = [str(arg) for arg in args]
        effective_timeout = timeout or self.timeout
        try:
            result = subprocess.run(
                [path, *arguments],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=effective_timeout,
                check=False,
                shell=False,
            )
            return CommandResult(result.returncode, result.stdout, result.stderr)
        except subprocess.TimeoutExpired:
            return CommandResult(124, "", executable + " timed out")
        except OSError as exc:
            return CommandResult(126, "", str(exc))
