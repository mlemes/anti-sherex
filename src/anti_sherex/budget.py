"""Pure budget arithmetic for caller-managed SQLite transactions."""

from __future__ import annotations

from typing import Any


def _nonnegative_int(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer")
    return value


def _now(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("now must be a number")
    return float(value)


def check(
    s: dict[str, Any],
    limits: dict[str, Any],
    now: float,
    storage: int,
    tokens: int,
    cost: int,
    screenshot: bool,
) -> str | None:
    """Check prospective charges; return a stable reason when a cap is exceeded."""
    _now(now)
    storage = _nonnegative_int("storage", storage)
    tokens = _nonnegative_int("tokens", tokens)
    cost = _nonnegative_int("cost", cost)
    if not isinstance(screenshot, bool):
        raise ValueError("screenshot must be a boolean")
    if s["tool_calls"] + 1 > limits["tool_calls"]:
        return "tool_calls"
    if screenshot and s["screenshots"] + 1 > limits["screenshots_per_task"]:
        return "screenshots_per_task"
    if screenshot:
        captures = [t for t in s["captures"] if now - t < 60]
        if len(captures) + 1 > limits["screenshots_per_minute"]:
            return "screenshots_per_minute"
    if s["storage"] + storage > limits["temporary_storage_mb"] * 1024 * 1024:
        return "temporary_storage_mb"
    if limits.get("tokens") is not None and s["tokens"] + tokens > limits["tokens"]:
        return "tokens"
    if (
        limits.get("cost_microusd") is not None
        and s["cost"] + cost > limits["cost_microusd"]
    ):
        return "cost_microusd"
    return None


def reserve(
    s: dict[str, Any],
    now: float,
    storage: int,
    tokens: int,
    cost: int,
    screenshot: bool,
) -> None:
    """Apply validated charges to state."""
    _now(now)
    storage = _nonnegative_int("storage", storage)
    tokens = _nonnegative_int("tokens", tokens)
    cost = _nonnegative_int("cost", cost)
    if not isinstance(screenshot, bool):
        raise ValueError("screenshot must be a boolean")
    s["tool_calls"] += 1
    s["storage"] += storage
    s["tokens"] += tokens
    s["cost"] += cost
    if screenshot:
        s["screenshots"] += 1
        s["captures"].append(now)


def reconcile(
    s: dict[str, Any], ticket: dict[str, Any], storage: int, tokens: int, cost: int
) -> str | None:
    """Replace ticket reservations with actual charges, refunding any difference."""
    for name, value in (("storage", storage), ("tokens", tokens), ("cost", cost)):
        _nonnegative_int(name, value)
    for name in ("storage", "tokens", "cost"):
        _nonnegative_int(f"ticket {name}", ticket[name])
    overrun = False
    for name, actual in (("storage", storage), ("tokens", tokens), ("cost", cost)):
        overrun |= actual > ticket[name]
        s[name] += actual - ticket[name]
    return "reservation_overrun" if overrun else None


def deadline(s: dict[str, Any], limits: dict[str, Any], now: float) -> float | None:
    """Return the earliest applicable absolute task or checkpoint expiry."""
    _now(now)
    ends = [now + limits["action_seconds"]]
    if limits.get("execution_seconds") is not None:
        ends.append(s["started"] + limits["execution_seconds"])
    if limits.get("seconds_without_checkpoint") is not None:
        ends.append(s["checkpoint"] + limits["seconds_without_checkpoint"])
    return min(ends) if ends else None


def expired(s: dict[str, Any], limits: dict[str, Any], now: float) -> str | None:
    """Return the stable reason for an elapsed task or checkpoint deadline."""
    _now(now)
    if (
        limits.get("execution_seconds") is not None
        and now >= s["started"] + limits["execution_seconds"]
    ):
        return "execution_seconds"
    if (
        limits.get("seconds_without_checkpoint") is not None
        and now >= s["checkpoint"] + limits["seconds_without_checkpoint"]
    ):
        return "seconds_without_checkpoint"
    return None


def exhausted(s):
    """A fully spent resource ends the task. Outstanding estimates may still shrink."""
    limits = s["policy"]["limits"]
    for counter, key, unit in (
        ("tool_calls", "tool_calls", 1),
        ("screenshots", "screenshots_per_task", 1),
        ("storage", "temporary_storage_mb", 1024**2),
        ("tokens", "tokens", 1),
        ("cost", "cost_microusd", 1),
    ):
        limit = limits[key]
        if limit is not None and s[counter] >= limit * unit:
            if not any(t.get(counter, 0) for t in s["pending"].values()):
                return key
    return None


def estimate_cost(input_tokens, output_tokens, *, input_rate, output_rate):
    """Round up to micro-USD. Rates are verified micro-USD per million tokens."""
    for value in (input_tokens, output_tokens, input_rate, output_rate):
        _nonnegative_int("usage or rate", value)
    return (
        input_tokens * input_rate + output_tokens * output_rate + 999_999
    ) // 1_000_000
