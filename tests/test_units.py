from anti_sherex.budget import check, reconcile
from anti_sherex.progress import detect, observe
from anti_sherex.runner import authorized


def test_checks():
    from anti_sherex.policy import policy

    p = policy()
    s = dict(
        tool_calls=200,
        screenshots=0,
        tokens=0,
        cost=0,
        storage=0,
        captures=[],
        started=1,
        checkpoint=1,
    )
    assert check(s, p["limits"], 2, 0, 0, 0, False)
    s["tool_calls"] = 0
    assert check(s, p["limits"], 2, 0, 0, 0, False) is None
    assert check(s, p["limits"], 2, 101 * 1024**2, 0, 0, False)
    assert reconcile(s, dict(storage=0, tokens=0, cost=0), 0, 0, 0) is None
    assert not authorized(["sh", "-c", "echo hello"], p["permissions"])


def test_detect():
    from anti_sherex.policy import policy

    cfg = policy()["detection"]
    history = []
    for i in range(3):
        reason, item = detect(history, ["build", str(i)], "retry", cfg)
        if i < 2:
            assert not reason
            history.append(item)
    assert reason
    metrics = {}
    assert observe(metrics, None, 1)[0] == "unknown"
    observe(metrics, {"failures": 4}, 1)
    assert observe(metrics, {"failures": 2}, 2) == ("progress", 1)


def test_regressions():
    import sys

    from anti_sherex.budget import deadline

    assert (
        deadline(
            dict(started=0, checkpoint=0),
            dict(action_seconds=2, execution_seconds=9),
            0,
        )
        == 2
    )
    cfg = dict(repetitions=3, window=12)
    h = [detect([], ["x"], None, cfg)[1]] * 2
    assert detect(h, ["x"], None, cfg)[0]
    assert authorized(
        [sys.executable],
        dict(
            privilege_escalation="deny",
            commands=[dict(argv=[sys.executable], capabilities=[])],
        ),
    )


def test_reliable_cost():
    from anti_sherex.budget import estimate_cost

    assert estimate_cost(10, 3, input_rate=100_000, output_rate=500_000) == 3


def test_install_needs_approval():
    import sys

    argv = [sys.executable, "-m", "pip", "install", "example"]
    assert not authorized(argv, dict(commands=[dict(argv=argv, capabilities=[])]))
