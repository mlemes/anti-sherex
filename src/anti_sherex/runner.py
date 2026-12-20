"""Run explicitly authorized commands with a minimal, isolated environment.

The exact argv allowlist is an operational safeguard, not a security boundary.
Allowed programs can still perform arbitrary work with the caller's OS access.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from collections.abc import Mapping
from pathlib import Path

_CAPABILITIES = {"software_installation", "external_network", "privilege_escalation"}
_RISKY_PROGRAMS: dict[str, frozenset[str]] = {
    "pip": frozenset({"software_installation", "external_network"}),
    "pip3": frozenset({"software_installation", "external_network"}),
    "uv": frozenset({"software_installation", "external_network"}),
    "npm": frozenset({"software_installation", "external_network"}),
    "pnpm": frozenset({"software_installation", "external_network"}),
    "yarn": frozenset({"software_installation", "external_network"}),
    "apt": frozenset(
        {"software_installation", "external_network", "privilege_escalation"}
    ),
    "apt-get": frozenset(
        {"software_installation", "external_network", "privilege_escalation"}
    ),
    "dnf": frozenset(
        {"software_installation", "external_network", "privilege_escalation"}
    ),
    "yum": frozenset(
        {"software_installation", "external_network", "privilege_escalation"}
    ),
    "brew": frozenset({"software_installation", "external_network"}),
    "sudo": frozenset({"privilege_escalation"}),
    "su": frozenset({"privilege_escalation"}),
    "curl": frozenset({"external_network"}),
    "wget": frozenset({"external_network"}),
}


def _resolved_executable(program: str) -> str | None:
    candidate = Path(program)
    if os.name == "nt" and (
        not candidate.is_absolute() or candidate.suffix.lower() != ".exe"
    ):
        return None
    if candidate.is_absolute():
        return str(candidate.resolve()) if candidate.is_file() else None
    if "/" in program or "\\" in program:
        return None
    found = shutil.which(program, path=os.defpath)
    return str(Path(found).resolve()) if found else None


def authorized(argv: list[str], permissions: Mapping[str, object]) -> bool:
    """Return whether argv is an exact allowlist entry and its risks are approved."""
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(arg, str) for arg in argv)
    ):
        return False
    commands = permissions.get("commands", [])
    if not isinstance(commands, list):
        return False
    entry = next(
        (
            item
            for item in commands
            if isinstance(item, dict) and item.get("argv") == argv
        ),
        None,
    )
    if entry is None:
        return False
    capabilities = entry.get("capabilities", [])
    if not isinstance(capabilities, list) or not all(
        isinstance(item, str) for item in capabilities
    ):
        return False
    required = _RISKY_PROGRAMS.get(Path(argv[0]).name.lower(), frozenset())
    for capability in required.union(capabilities):
        if (
            permissions.get(capability) != "approval_required"
            or capability not in capabilities
        ):
            return False
    return _resolved_executable(argv[0]) is not None


def _kill_process(process: subprocess.Popen[bytes]) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif process.poll() is None:  # Best effort on Windows.
        process.kill()


def execute(argv: list[str], permissions: Mapping[str, object], timeout: float) -> int:
    """Execute authorized argv; return 124 on timeout and discard all output."""
    if not authorized(argv, permissions):
        raise PermissionError("command is not authorized")
    executable = _resolved_executable(argv[0])
    assert executable is not None
    safe_env = {"PATH": os.defpath, "LANG": "C", "LC_ALL": "C"}
    process = subprocess.Popen(
        [executable, *argv[1:]],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=safe_env,
        start_new_session=(os.name == "posix"),
        shell=False,
    )
    try:
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process(process)
            process.wait()
            return 124
    finally:
        _kill_process(process)
