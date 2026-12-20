"""Independent black-box acceptance tests for anti_sherex.supervisor."""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from anti_sherex.supervisor import Blocked, Supervisor


def _make_png(color: tuple[int, int, int], size: tuple[int, int] = (64, 64)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _all_text_under(root: Path) -> str:
    chunks: list[str] = []
    for path in root.rglob("*"):
        if path.is_file():
            try:
                chunks.append(path.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
    return "\n".join(chunks)


def test_create_and_reopen_status_defaults(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-init")
    assert isinstance(sup.secret, str) and sup.secret

    status = sup.status()
    expected_keys = {
        "state",
        "tool_calls",
        "screenshots",
        "storage",
        "tokens",
        "failures",
        "spawned",
        "active",
    }
    assert expected_keys.issubset(status.keys())
    assert status["state"] == "CLOSED"
    assert status["tool_calls"] == 0
    assert status["screenshots"] == 0
    assert status["storage"] == 0
    assert status["tokens"] == 0
    assert status["failures"] == 0
    assert status["active"] == 1

    reopened = Supervisor(tmp_path, "task-init")
    assert getattr(reopened, "secret", None) is None
    assert reopened.status()["state"] == "CLOSED"
    assert reopened.status()["active"] == 1


@pytest.mark.parametrize("bad_task", ["", "   ", "\n\t"])
def test_invalid_task_raises_value_error(tmp_path: Path, bad_task: str) -> None:
    with pytest.raises(ValueError):
        Supervisor.create(tmp_path, bad_task)


@pytest.mark.parametrize(
    "bad_policy",
    [
        {"limits": {"tool_calls": -1}},
        {"limits": {"consecutive_failures": 0}},
        {"limits": {"actions_without_progress": 0}},
        {"limits": {"temporary_storage_mb": -5}},
        {"limits": {"concurrent_agents": 0}},
    ],
)
def test_invalid_policy_raises_value_error(
    tmp_path: Path, bad_policy: dict[str, object]
) -> None:
    with pytest.raises(ValueError):
        Supervisor.create(tmp_path, "task-bad-policy", policy=bad_policy)


def test_partial_nested_policy_preserves_other_defaults(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-partial",
        policy={"limits": {"consecutive_failures": 2}},
    )
    # Default concurrent_agents (4, including root) should still apply.
    for _ in range(3):
        sup.spawn()
    with pytest.raises(Blocked):
        sup.spawn()

    sup.reset(sup.secret)
    sup.finish(sup.reserve(["probe"]), evidence={"milestone": "checked"})
    # Overridden consecutive_failures (2) should trip on 2 failures.
    for _ in range(2):
        ticket = sup.reserve(["pytest"])
        sup.finish(ticket, success=False, error="boom")
    assert sup.status()["state"] == "OPEN"


def test_shared_and_reopened_accounting(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-shared")
    child = sup.spawn()

    t1 = sup.reserve(["ls"], agent="root", tokens=10, storage=1)
    sup.finish(t1, success=True, tokens=5, storage=1)

    t2 = sup.reserve(["cat", "a.txt"], agent=child, tokens=20, storage=2)
    sup.finish(t2, success=True)

    status = sup.status()
    assert status["tool_calls"] == 2
    assert status["tokens"] == 5
    assert status["storage"] > 0

    reopened = Supervisor(tmp_path, "task-shared")
    reopened_status = reopened.status()
    assert reopened_status["tool_calls"] == status["tool_calls"]
    assert reopened_status["tokens"] == status["tokens"]
    assert reopened_status["storage"] == status["storage"]


def test_concurrent_spawn_retire_and_total_spawn_limits(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-spawn")
    children = [sup.spawn() for _ in range(3)]
    assert sup.status()["active"] == 4
    assert sup.status()["spawned"] == 3

    with pytest.raises(Blocked):
        sup.spawn()

    sup.retire(children[0])
    assert sup.status()["active"] == 3

    sup.reset(sup.secret)
    sup.finish(sup.reserve(["probe"]), evidence={"milestone": "checked"})
    # Cycle spawn/retire up to default total_spawned_agents = 10.
    for _ in range(7):
        c = sup.spawn()
        sup.retire(c)

    assert sup.status()["spawned"] == 10
    with pytest.raises(Blocked):
        sup.spawn()


def test_concurrent_thread_reservations_respect_budget(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-threads",
        policy={"limits": {"tool_calls": 5, "actions_without_progress": 20}},
    )

    def _worker(i) -> bool:
        try:
            ticket = sup.reserve(["echo", str(i)])
        except Blocked:
            return False
        sup.finish(ticket, success=True, evidence={"milestone": str(i)})
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(10)))

    assert 1 <= sum(results) <= 5
    for i in range(sum(results), 5):
        sup.finish(
            sup.reserve(["catch-up", str(i)]), evidence={"milestone": f"catch-up{i}"}
        )
    assert sup.status()["tool_calls"] == 5


def test_tool_calls_exhaustion(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-tool-limit",
        policy={"limits": {"tool_calls": 2}},
    )
    for i in range(2):
        t = sup.reserve(["echo", str(i)])
        sup.finish(t, success=True, evidence={"milestone": f"m{i}"})

    with pytest.raises(Blocked):
        sup.reserve(["echo", "3"])


def test_tokens_exhaustion(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-token-limit",
        policy={"limits": {"tokens": 100}},
    )
    t = sup.reserve(["llm"], tokens=100)
    sup.finish(t, success=True, tokens=100, evidence={"milestone": "m1"})

    with pytest.raises(Blocked):
        sup.reserve(["llm"], tokens=1)


def test_screenshots_exhaustion(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-screenshot-limit",
        policy={"limits": {"screenshots_per_task": 2}},
    )
    for i in range(2):
        t = sup.reserve(["snap"], screenshot=True)
        sup.finish(t, success=True, evidence={"milestone": f"s{i}"})

    assert sup.status()["screenshots"] == 2
    with pytest.raises(Blocked):
        sup.reserve(["snap"], screenshot=True)


def test_storage_exhaustion(tmp_path: Path) -> None:
    sup = Supervisor.create(
        tmp_path,
        "task-storage-limit",
        policy={"limits": {"temporary_storage_mb": 1}},
    )
    # 2 MiB exceeds 1 MB whether storage is accounted in bytes or MB.
    with pytest.raises(Blocked):
        t = sup.reserve(["dd"], storage=2 * 1024 * 1024)
        sup.finish(t, success=True, storage=2 * 1024 * 1024)
        sup.reserve(["echo", "after"])


def test_consecutive_failures_trip_and_success_resets(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-failures")

    for _ in range(2):
        t = sup.reserve(["pytest"])
        sup.finish(t, success=False, error="fail")
    assert sup.status()["failures"] == 2
    assert sup.status()["state"] == "CLOSED"

    ok = sup.reserve(["pytest", "-q"])
    sup.finish(ok, success=True, evidence={"milestone": "green"})
    assert sup.status()["failures"] == 0

    for i in range(3):
        t = sup.reserve(["pytest", str(i)])
        sup.finish(t, success=False, error="fail")
    assert sup.status()["state"] == "OPEN"

    with pytest.raises(Blocked):
        sup.reserve(["pytest"])


def test_progress_evidence_vs_repeated_loops(tmp_path: Path) -> None:
    # Default actions_without_progress is 5.
    sup_loop = Supervisor.create(
        tmp_path, "task-loop", {"detection": {"repetitions": 6}}
    )
    for _ in range(5):
        t = sup_loop.reserve(["pytest"], strategy="same")
        sup_loop.finish(t, success=True)

    with pytest.raises(Blocked):
        sup_loop.reserve(["pytest"], strategy="same")

    sup_prog = Supervisor.create(tmp_path, "task-progress")
    for i in range(4):
        t = sup_prog.reserve(["pytest"], strategy="same")
        sup_prog.finish(t, success=True, evidence={"failures": 5 - i})

    for i in range(4):
        t = sup_prog.reserve(["build"], strategy=f"s{i}")
        sup_prog.finish(t, success=True, evidence={"milestone": f"m{i}"})

    assert sup_prog.status()["tool_calls"] == 8
    assert sup_prog.status()["state"] == "CLOSED"


def test_unauthorized_and_authorized_reset(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-reset")
    for i in range(3):
        t = sup.reserve(["pytest", str(i)])
        sup.finish(t, success=False, error="fail")
    assert sup.status()["state"] == "OPEN"

    with pytest.raises(Blocked):
        sup.reset("wrong-secret")
    assert sup.status()["state"] == "OPEN"

    reopened = Supervisor(tmp_path, "task-reset")
    with pytest.raises(Blocked):
        reopened.reset("wrong-secret")

    sup.reset(sup.secret)
    assert sup.status()["state"] in {"CLOSED", "HALF_OPEN"}
    t = sup.reserve(["echo", "recovered"])
    sup.finish(t, success=True, evidence={"milestone": "recovered"})


def test_image_capture_deduplication_and_max_bytes(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-capture", {"detection": {"repetitions": 4}})
    red_png = _make_png((255, 0, 0))
    green_png = _make_png((0, 255, 0))

    p1 = sup.capture(lambda: red_png, max_bytes=50_000)
    p2 = sup.capture(lambda: red_png, max_bytes=50_000)
    p3 = sup.capture(lambda: green_png, max_bytes=50_000)

    assert isinstance(p1, Path) and p1.exists()
    assert p1.stat().st_size <= 50_000
    assert p2 == p1
    assert isinstance(p3, Path) and p3.exists()
    assert p3 != p1


def test_secret_and_sensitive_data_redaction(tmp_path: Path) -> None:
    sup = Supervisor.create(tmp_path, "task-redact")
    bearer = "super-secret-bearer-token-123"
    api_key = "sk-secret-key-99999"

    t = sup.reserve(["curl", "-H", f"Authorization: Bearer {bearer}"])
    sup.finish(t, success=False, error=f"auth failed for api_key={api_key}")

    persisted = _all_text_under(tmp_path)
    assert sup.secret not in persisted
    assert bearer not in persisted
    assert api_key not in persisted
