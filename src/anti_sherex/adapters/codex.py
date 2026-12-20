"""Supplementary Codex PreToolUse gate. Codex owns execution after admission."""

import json
import re
import sys

from ..runner import authorized


def admit(supervisor, event):
    if event["hook_event_name"] != "PreToolUse" or event["tool_name"] != "Bash":
        return False
    command = event["tool_input"]["command"]
    if not re.fullmatch(r"[a-zA-Z0-9_./+-]+(?: [a-zA-Z0-9_./+-]+)*", command):
        return False
    argv = command.split(" ")
    if not authorized(argv, supervisor.policy()["permissions"]):
        return False
    # Charge the admission itself. No assumption about eventual command success.
    supervisor.finish(supervisor.reserve(argv))
    return True


def hook(supervisor):
    try:
        if admit(supervisor, json.loads(sys.stdin.buffer.read(65537))):
            return {}
    except Exception:
        pass
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Anti-Sherex denied this request. Check task status, policy and hook input.",
        }
    }
