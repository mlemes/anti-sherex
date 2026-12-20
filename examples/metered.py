"""Trusted-host example using a synthetic validator and meter."""

from pathlib import Path
from tempfile import TemporaryDirectory

from anti_sherex.supervisor import Supervisor

with TemporaryDirectory() as root:
    s = Supervisor.create(Path(root).resolve(), "example", {"limits": {"tokens": 500}})
    child = s.spawn()
    for defects in ([True, True], [False, True], [False, False]):
        ticket = s.reserve(["validate"], agent=child, tokens=100)
        # A real adapter enforces the maximum upstream and reads usage from the provider.
        s.finish(ticket, tokens=75, evidence={"failures": sum(defects)}, consumption=75)
    s.retire(child)
    assert s.status()["tokens"] == 225 and s.status()["state"] == "CLOSED"
    print(s.status())
