import io
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from anti_sherex import store
from anti_sherex.runner import authorized, execute
from anti_sherex.supervisor import Blocked, Supervisor


def contender(args):
    root, i = args
    try:
        Supervisor(root, "race").reserve(["tool", str(i)], tokens=2)
    except Blocked:
        return 0
    return 1


def test_process_race(tmp_path):
    s = Supervisor.create(tmp_path, "race", {"limits": {"tokens": 4}})
    with ProcessPoolExecutor(4) as pool:
        assert sum(pool.map(contender, [(tmp_path, i) for i in range(12)])) == 2
    assert s.status()["tokens"] == 4
    assert s.report()["incidents"][0]["reason"] == "tokens"


def test_expired_reservation_and_recovery(tmp_path, monkeypatch):
    s = Supervisor.create(tmp_path, "crash")
    ticket = s.reserve(["probe"], storage=8, tokens=4)
    monkeypatch.setattr(store, "time", lambda: s_start + 70)
    s_start = __import__("time").time()
    assert s.status()["reason"] == "worker_deadline"
    s.reset(s.secret)
    assert s.status()["state"] == "HALF_OPEN"
    assert s.status()["storage"] == 8
    with pytest.raises(Blocked):
        s.finish(ticket)
    probe = s.reserve(["fix"])
    with pytest.raises(Blocked):
        s.reserve(["other"])
    s.finish(probe)
    assert s.status()["reason"] == "failed_probe"
    s.reset(s.secret)
    s.finish(s.reserve(["validate"]), evidence={"milestone": "verified"})
    assert s.status()["state"] == "CLOSED"


def test_negative_usage_replay_and_overrun(tmp_path):
    s = Supervisor.create(tmp_path, "meter", {"limits": {"cost_microusd": 10}})
    with pytest.raises(ValueError):
        s.reserve(["model"], tokens=-1)
    t = s.reserve(["model"], cost=10)
    s.finish(t, cost=3)
    with pytest.raises(Blocked):
        s.finish(t)
    assert s.status()["cost"] == 3
    t = s.reserve(["model"], cost=7)
    s.finish(t, cost=9)
    assert s.status()["reason"] == "reservation_overrun"
    assert s.status()["cost"] == 12
    with pytest.raises(Blocked):
        s.reset(s.secret)


def test_no_progress_and_low_efficiency(tmp_path):
    s = Supervisor.create(
        tmp_path,
        "drift",
        {"detection": {"min_efficiency": 0.5, "low_efficiency_streak": 2}},
    )
    for i in range(3):
        s.finish(
            s.reserve(["measure", str(i)]), evidence={"loss": 10 - i}, consumption=4
        )
    assert s.status()["reason"] == "low_efficiency"
    assert s.status()["efficiency"] == 0.25


@pytest.mark.parametrize(
    ("calls", "reason"),
    [
        (["X", "x", " x "], "repeated_normalized"),
        (["x", "y", "x", "y"], "repeated_sequence"),
        (["a", "b", "c"], "repeated_strategy"),
    ],
)
def test_loop(tmp_path, calls, reason):
    s = Supervisor.create(tmp_path, "loop")
    with pytest.raises(Blocked):
        for c in calls:
            s.finish(
                s.reserve(
                    [c], strategy="same" if reason == "repeated_strategy" else None
                )
            )
    assert s.status()["reason"] == reason


def test_repeated_errors(tmp_path):
    s = Supervisor.create(tmp_path, "errors")
    for i in range(3):
        s.finish(s.reserve([str(i)]), success=False, error=f"timeout at {i}")
    assert s.status()["reason"] == "repeated_error"


def png(color):
    stream = io.BytesIO()
    Image.new("RGB", (20, 20), color).save(stream, "PNG")
    return stream.getvalue()


def test_retention(tmp_path, monkeypatch):
    s = Supervisor.create(tmp_path, "expire")
    artifact = s.capture(lambda: png((42, 1, 2)), 4096)
    assert artifact == s.capture(lambda: png((43, 1, 2)), 4096)
    other = artifact.parent / "user.png"
    other.write_bytes(b"private")
    clock = s.status()["started"] + 90000
    monkeypatch.setattr(store, "time", lambda: clock)
    s.expire()
    assert not artifact.exists() and other.read_bytes() == b"private"
    assert s.status()["storage"] == 0


def test_rate_precedes_capture(tmp_path):
    s = Supervisor.create(tmp_path, "rate", {"limits": {"screenshots_per_minute": 1}})
    s.capture(lambda: png("red"), 4096)
    with pytest.raises(Blocked):
        s.capture(lambda: pytest.fail("capture ran"), 4096)
    assert s.status()["reason"] == "screenshots_per_minute"


def test_invalid_image_and_oversize(tmp_path):
    s = Supervisor.create(tmp_path, "image")
    with pytest.raises(ValueError):
        s.capture(lambda: b"bad", 1)
    assert s.status()["failures"] == 1 and s.status()["screenshots"] == 1
    assert not list((s.path / "artifacts").iterdir())


@pytest.mark.parametrize("task", ["../task", "/absolute", "a/b", "..", "x\\y"])
def test_traversal(tmp_path, task):
    with pytest.raises(ValueError):
        Supervisor.create(tmp_path, task)


@pytest.mark.skipif(os.name != "posix", reason="requires symlink permissions")
def test_symlinks(tmp_path, monkeypatch):
    s = Supervisor.create(tmp_path, "sym")
    artifact = s.capture(lambda: png("blue"), 2048)
    dest = tmp_path / "owned"
    artifact.rename(dest)
    artifact.symlink_to(dest)
    clock = s.status()["started"] + 90000
    monkeypatch.setattr(store, "time", lambda: clock)
    with pytest.raises(Blocked):
        s.expire()
    assert dest.exists()
    (s.path / "audit.jsonl").unlink()
    (s.path / "audit.jsonl").symlink_to(dest)
    with pytest.raises(Blocked):
        s.reserve(["x"])
    assert dest.read_bytes() == png("blue")


def test_corruption(tmp_path):
    s = Supervisor.create(tmp_path, "corrupt")
    db = s.path / "ledger.sqlite"
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE ledger SET data='{}'")
    conn.close()
    with pytest.raises(Blocked):
        s.reserve(["echo"])
    db.unlink()
    with pytest.raises(Blocked):
        s.status()
    assert not db.exists()


def cli(tmp_path, *args, payload="", code=0):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from anti_sherex.cli import main;raise SystemExit(main())",
            "--root",
            str(tmp_path),
            "--task",
            "cli",
            *args,
        ],
        text=True,
        capture_output=True,
        input=payload,
        env={**os.environ, "PYTHONPATH": str(Path("src").absolute())},
    )
    assert result.returncode == code, result.stderr
    return json.loads(result.stdout)


def test_cli_hook_and_policy_pin(tmp_path):
    event = json.dumps(
        dict(
            tool_name="Bash",
            hook_event_name="PreToolUse",
            tool_input={"command": "echo ready"},
        )
    )
    for payload in (event, "{"):
        assert (
            cli(tmp_path, "hook", payload=payload)["hookSpecificOutput"][
                "permissionDecision"
            ]
            == "deny"
        )
    cli(tmp_path, "init", "--policy", "examples/demo.yaml")
    cli(
        tmp_path,
        "run",
        "--policy",
        "policies/default.yaml",
        "--",
        "echo",
        "ready",
        code=3,
    )
    cli(tmp_path, "run", "--", "pip", "install", "example", code=3)
    if os.name == "posix":
        assert cli(tmp_path, "hook", payload=event) == {}
        assert cli(tmp_path, "run", "--", "echo", "ready")["status"]["tool_calls"] == 2
        assert (
            cli(tmp_path, "hook", payload=event)["hookSpecificOutput"][
                "permissionDecision"
            ]
            == "deny"
        )
        assert cli(tmp_path, "report")["incidents"]
        cli(tmp_path, "reset", payload="wrong", code=3)


def test_timeout_and_denial():
    argv = [sys.executable, "-c", "import time; time.sleep(3)"]
    perm = dict(commands=[dict(argv=argv, capabilities=[])])
    assert execute(argv, perm, 0.05) == 124
    with pytest.raises(PermissionError):
        execute(argv + ["extra"], perm, 1)
    perm["commands"][0]["capabilities"] = ["external_network"]
    assert not authorized(argv, perm)


def test_replay_audit_and_expire_after_crash(tmp_path, monkeypatch):
    s = Supervisor.create(tmp_path, "replay")
    artifact = s.capture(lambda: png("blue"), 4096)
    audit = s.path / "audit.jsonl"
    expected = audit.read_bytes()
    audit.write_bytes(expected[:-15])
    clock = s.status()["started"] + 90000
    assert audit.read_bytes() == expected
    artifact.unlink()
    monkeypatch.setattr(store, "time", lambda: clock)
    s.expire()
    assert s.status()["storage"] == 0
    assert all(json.loads(line)["event"] for line in audit.read_text().splitlines())


def test_immediate_hard_limit(tmp_path):
    s = Supervisor.create(tmp_path, "limit", {"limits": {"screenshots_per_task": 1}})
    s.capture(lambda: png("red"), 4096)
    assert s.status()["state"] == "OPEN"
    with pytest.raises(Blocked):
        s.reset(s.secret)
    with pytest.raises(Blocked):
        s.reserve(["another"])


def test_cli_validation_probe(tmp_path):
    argv = [sys.executable, "-I", "-c", "pass"]
    s = Supervisor.create(
        tmp_path,
        "cli",
        {
            "limits": {"actions_without_progress": 1},
            "permissions": {
                "commands": [{"argv": argv, "validation": True, "capabilities": []}]
            },
        },
    )
    s.finish(s.reserve(["unknown"]))
    cli(tmp_path, "reset", payload=s.secret)
    assert cli(tmp_path, "run", "--", *argv)["status"]["state"] == "CLOSED"
    assert cli(tmp_path, "run", "--", *argv)["status"]["state"] == "OPEN"
