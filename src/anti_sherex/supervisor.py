"""The trusted adapter owns action identity, reservations and objective evidence."""

import secrets
from time import time

from . import budget, progress
from .deduplication import fingerprint, similar
from .policy import policy as validate
from .store import Blocked, initialize, regular, task_path, transaction


def snapshot(s):
    return {
        k: s[k]
        for k in (
            "state",
            "reason",
            "tool_calls",
            "screenshots",
            "tokens",
            "cost",
            "storage",
            "failures",
            "idle",
            "progress",
            "efficiency",
            "spawned",
            "started",
            "checkpoint",
        )
    } | dict(
        active=len(s["agents"]), pending=len(s["pending"]), retained=len(s["images"])
    )


def trip(s, reason, now):
    if s["state"] != "OPEN":
        s.update(state="OPEN", reason=reason)
        s["incidents"].append(
            snapshot(s)
            | dict(
                time=now,
                recovery="Stop workers, inspect measurements and limits, then authorize one different validation probe. Start a reviewed new task for exhausted quotas.",
            )
        )


def refresh(s, now):
    if now < s["checkpoint"]:
        trip(s, "clock_regression", now)
    reason = budget.expired(s, s["policy"]["limits"], now)
    if reason:
        trip(s, reason, now)
    if any(t["deadline"] <= now for t in s["pending"].values()):
        trip(s, "worker_deadline", now)


def gate(s):
    if s["state"] == "OPEN":
        return s["reason"]
    if s["state"] == "HALF_OPEN" and s["pending"]:
        return "recovery probe in flight"
    return None


class Supervisor:
    secret = None

    def __init__(self, root, task, *, evaluator=progress.observe):
        self.path = task_path(root, task)
        self.evaluate = evaluator

    @classmethod
    def create(cls, root, task, policy=None, *, evaluator=progress.observe):
        self = cls(root, task, evaluator=evaluator)
        self.secret = secrets.token_urlsafe(32)
        now = time()
        initialize(
            self.path,
            dict(
                version=1,
                task=task,
                policy=validate(policy),
                auth=progress.digest(self.secret),
                started=now,
                checkpoint=now,
                state="CLOSED",
                reason=None,
                incidents=[],
                agents={"root": None},
                spawned=0,
                tool_calls=0,
                screenshots=0,
                captures=[],
                storage=0,
                tokens=0,
                cost=0,
                pending={},
                images={},
                history=[],
                errors=[],
                metrics={},
                progress="unknown",
                efficiency=None,
                low=0,
                idle=0,
                failures=0,
            ),
        )
        return self

    def status(self):
        with transaction(self.path, "check") as (s, now):
            refresh(s, now)
            return snapshot(s)

    def report(self):
        with transaction(self.path, "check") as (s, now):
            refresh(s, now)
            return dict(status=snapshot(s), incidents=s["incidents"])

    def policy(self):
        with transaction(self.path, "read") as (s, _):
            return s["policy"]

    def spawn(self, parent="root"):
        with transaction(self.path, "spawn") as (s, now):
            refresh(s, now)
            limits = s["policy"]["limits"]
            if s["state"] != "CLOSED":
                reason = s["reason"] or "probe required"
            elif parent not in s["agents"]:
                raise Blocked("inactive parent")
            elif len(s["agents"]) >= limits["concurrent_agents"]:
                reason = "concurrent_agents"
                trip(s, reason, now)
            elif s["spawned"] >= limits["total_spawned_agents"]:
                reason = "total_spawned_agents"
                trip(s, reason, now)
            else:
                agent = secrets.token_hex(16)
                s["agents"][agent] = parent
                s["spawned"] += 1
                return agent
        raise Blocked(reason)

    def retire(self, agent):
        with transaction(self.path, "retire") as (s, _):
            if (
                agent == "root"
                or agent not in s["agents"]
                or agent in s["agents"].values()
                or any(t["agent"] == agent for t in s["pending"].values())
            ):
                raise Blocked("invalid or busy agent")
            del s["agents"][agent]

    def reserve(
        self,
        argv,
        *,
        agent="root",
        storage=0,
        tokens=0,
        cost=0,
        screenshot=False,
        strategy=None,
    ):
        with transaction(self.path, "reserve") as (s, now):
            refresh(s, now)
            limits = s["policy"]["limits"]
            cfg = s["policy"]["detection"]
            reason = gate(s)
            if not reason:
                if agent not in s["agents"]:
                    raise Blocked("inactive agent")
                reason = budget.check(s, limits, now, storage, tokens, cost, screenshot)
                loop, item = progress.detect(s["history"], argv, strategy, cfg)
                reason = reason or loop
                if reason:
                    trip(s, reason, now)
                elif len(s["pending"]) >= min(
                    limits["concurrent_agents"],
                    limits["actions_without_progress"] - s["idle"],
                    limits["consecutive_failures"] - s["failures"],
                ):
                    reason = "wait for outstanding reservations"
                else:
                    ticket = secrets.token_hex(16)
                    budget.reserve(s, now, storage, tokens, cost, screenshot)
                    s["history"] = (s["history"] + [item])[-cfg["window"] :]
                    s["pending"][ticket] = dict(
                        agent=agent,
                        storage=storage,
                        tokens=tokens,
                        cost=cost,
                        deadline=budget.deadline(s, limits, now),
                    )
                    return ticket
        raise Blocked(reason)

    def remaining(self, ticket):
        with transaction(self.path, "check") as (s, now):
            refresh(s, now)
            if s["state"] != "OPEN" and ticket in s["pending"]:
                return s["pending"][ticket]["deadline"] - now
        raise Blocked("reservation unavailable")

    def finish(
        self,
        ticket,
        *,
        success=True,
        error="",
        evidence=None,
        storage=0,
        tokens=0,
        cost=0,
        consumption=1,
    ):
        if type(success) is not bool:
            raise ValueError("expected boolean success")
        with transaction(self.path, "finish") as (s, now):
            refresh(s, now)
            self._finish(
                s,
                now,
                ticket,
                success,
                error,
                evidence,
                storage,
                tokens,
                cost,
                consumption,
            )

    def _finish(
        self,
        s,
        now,
        ticket,
        success,
        error,
        evidence,
        storage,
        tokens,
        cost,
        consumption,
    ):
        t = s["pending"].pop(ticket, None)
        if t is None:
            raise Blocked("invalid or spent ticket")
        limits = s["policy"]["limits"]
        cfg = s["policy"]["detection"]
        overrun = budget.reconcile(s, t, storage, tokens, cost)
        if overrun:
            s["overrun"] = True
            trip(s, overrun, now)
        status, eff = self.evaluate(s["metrics"], evidence, consumption)
        if status not in ("unknown", "progress", "stalled"):
            raise ValueError("invalid evaluator result")
        s.update(progress=status, efficiency=eff)
        s["failures"] = 0 if success else s["failures"] + 1
        s["low"] = (
            s["low"] + 1 if eff is not None and eff <= cfg["min_efficiency"] else 0
        )
        if status == "progress":
            s.update(idle=0, history=[], errors=[], checkpoint=now)
        else:
            s["idle"] += 1
            signature = (
                progress.error_signature(error) if not success and error else None
            )
            s["errors"] = (s["errors"] + [signature])[-cfg["window"] :]
            if signature and s["errors"].count(signature) >= cfg["repetitions"]:
                trip(s, "repeated_error", now)
        if s["failures"] >= limits["consecutive_failures"]:
            trip(s, "consecutive_failures", now)
        if s["idle"] >= limits["actions_without_progress"]:
            trip(s, "actions_without_progress", now)
        if s["low"] >= cfg["low_efficiency_streak"]:
            trip(s, "low_efficiency", now)
        exhausted = budget.exhausted(s)
        if exhausted and not s["pending"]:
            trip(s, exhausted, now)
        if s["state"] == "HALF_OPEN":
            if success and status == "progress":
                s.update(state="CLOSED", reason=None)
            else:
                trip(s, "failed_probe", now)

    def reset(self, secret):
        with transaction(self.path, "reset") as (s, now):
            if not secrets.compare_digest(progress.digest(secret), s["auth"]):
                raise Blocked("invalid authorization")
            if (
                budget.exhausted(s)
                or now >= s["started"] + s["policy"]["limits"]["execution_seconds"]
            ):
                raise Blocked("task quota exhausted")
            if s.get("overrun"):
                raise Blocked("meter overrun requires a new reviewed task")
            if s["state"] != "OPEN" or any(
                t["deadline"] > now for t in s["pending"].values()
            ):
                raise Blocked("need an open breaker with no live tickets")
            # Operator confirms expired workers are stopped. Keep all reserved charges.
            s.update(
                pending={},
                history=[],
                errors=[],
                idle=0,
                low=0,
                failures=0,
                checkpoint=now,
                state="HALF_OPEN",
                reason=None,
            )

    def _expire(self, s, now):
        for name, entry in list(s["images"].items()):
            if now - entry["created"] >= s["policy"]["limits"]["artifact_ttl_seconds"]:
                path = self.path / "artifacts" / name
                try:
                    self._verify(path, entry)
                    path.unlink()
                except FileNotFoundError:
                    # An earlier expiration may have unlinked before SQLite rolled back.
                    pass
                s["storage"] -= entry["bytes"]
                del s["images"][name]

    @staticmethod
    def _verify(path, entry):
        import hashlib

        st = regular(path)
        if (
            st.st_size != entry["bytes"]
            or st.st_ino != entry["inode"]
            or hashlib.sha256(path.read_bytes()).hexdigest() != entry["digest"]
        ):
            raise Blocked("artifact replaced")

    def expire(self):
        with transaction(self.path, "expire") as (s, now):
            self._expire(s, now)

    def capture(self, callback, max_bytes, *, agent="root"):
        self.expire()
        ticket = self.reserve(
            ["capture"], screenshot=True, storage=max_bytes, agent=agent
        )
        try:
            data = callback()
            if not isinstance(data, bytes) or len(data) > max_bytes:
                raise ValueError("capture exceeds reservation")
            fp = fingerprint(data)
        except Exception:
            self.finish(ticket, success=False, error="capture failed")
            raise
        with transaction(self.path, "capture") as (s, now):
            refresh(s, now)
            if s["state"] == "OPEN" or ticket not in s["pending"]:
                reason = s["reason"] or "expired capture"
                if ticket in s["pending"]:
                    self._finish(s, now, ticket, False, "", None, 0, 0, 0, 1)
            else:
                size = 0
                for name, entry in s["images"].items():
                    if similar(fp, entry, s["policy"]["detection"]["similarity_bits"]):
                        path = self.path / "artifacts" / name
                        self._verify(path, entry)
                        break
                else:
                    name = secrets.token_hex(16) + ".png"
                    path = self.path / "artifacts" / name
                    with path.open("xb") as out:
                        size = out.write(data)
                    s["images"][name] = dict(
                        **fp, created=now, bytes=size, inode=regular(path).st_ino
                    )
                self._finish(s, now, ticket, True, "", None, size, 0, 0, 1)
                return path
        raise Blocked(reason)
