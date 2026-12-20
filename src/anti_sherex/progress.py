"""Evaluate independently measured evidence and retain only opaque signatures."""

import hashlib
import json
import math
import re
import unicodedata


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def observe(metrics, evidence, consumption):
    """A first numerical observation establishes a baseline. Only new bests count."""
    if evidence is None:
        return "unknown", None
    if (
        not isinstance(evidence, dict)
        or len(evidence) != 1
        or consumption <= 0
        or not math.isfinite(consumption)
    ):
        raise ValueError("expected a single measurement and positive consumption")
    name, value = next(iter(evidence.items()))
    if name == "milestone":
        if not isinstance(value, str) or not value:
            raise ValueError("missing validation id")
        key = digest([name, value])
        if key in metrics:
            return "stalled", None
        metrics[key] = True
        return "progress", None
    if name == "metric":
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("name"), str)
            or not value["name"]
        ):
            raise ValueError("missing metric name")
        name, value = "metric:" + value["name"], value.get("value")
    elif name not in ("loss", "errors", "failures"):
        return "unknown", None
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("expected finite loss")
    key = digest(name)
    old = metrics.get(key)
    if old is None:
        metrics[key] = [value, value]
        return "unknown", None
    previous, best = old
    metrics[key] = [value, min(value, best)]
    return ("progress" if value < best else "stalled"), (previous - value) / consumption


def detect(history, argv, strategy, cfg):
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(x, str) for x in argv)
    ):
        raise ValueError("invalid argv")
    if strategy is not None and not isinstance(strategy, str):
        raise ValueError("invalid strategy")
    normalized = [
        " ".join(unicodedata.normalize("NFKC", x).casefold().split()) for x in argv
    ]
    item = dict(
        exact=digest(argv),
        normalized=digest(normalized),
        strategy=digest(strategy) if strategy else None,
    )
    seq = [*history[-cfg["window"] :], item]
    n = cfg["repetitions"]
    # A second full cycle is a stronger signal than one repeated call.
    commands = [i["normalized"] for i in seq]
    for length in range(2, len(seq) // 2 + 1):
        cycle = commands[-length:]
        if len(set(cycle)) > 1 and commands[-length * 2 :] == cycle * 2:
            return "repeated_sequence", item
    for key, value in item.items():
        if value and sum(x[key] == value for x in seq) >= n:
            return "repeated_" + key, item
    return None, item


def error_signature(error: str) -> str:
    """Return a stable digest after removing volatile details."""
    if not isinstance(error, str):
        raise ValueError("error must be a string")
    normalized = unicodedata.normalize("NFKC", error).casefold()
    normalized = re.sub(r"\b\d+(?:\.\d+)?\b", "#", normalized)
    normalized = re.sub(r"0x[0-9a-f]+", "0x#", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return hashlib.sha256(normalized.encode()).hexdigest()
