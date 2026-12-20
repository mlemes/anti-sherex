"""Validate and pin a complete operator policy at task creation."""

from pathlib import Path

import yaml


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        result = super().construct_mapping(node, deep)
        if len(result) != len(node.value):
            raise ValueError("duplicate policy key")
        return result


def read(path):
    data = yaml.load(Path(path).read_text(encoding="utf8"), Loader=Loader)
    if not isinstance(data, dict):
        raise ValueError("expected a YAML mapping")
    return data


def policy(overrides=None):
    p = read(Path(__file__).with_name("default.yaml"))
    if overrides is not None:
        if not isinstance(overrides, dict):
            raise ValueError("invalid policy")
        for section, values in overrides.items():
            if (
                section not in p
                or not isinstance(values, dict)
                or values.keys() - p[section].keys()
            ):
                raise ValueError("unknown policy section or key")
            p[section].update(values)
    for key, n in p["limits"].items():
        if key in {"tokens", "cost_microusd"} and n is None:
            continue
        if type(n) is not int or not 1 <= n <= 2**53:
            raise ValueError(f"invalid limit {key}")
    for key, n in p["detection"].items():
        if key == "min_efficiency" and type(n) in (int, float) and 0 <= n < 1e100:
            continue
        if (
            type(n) is not int
            or not 0 <= n <= 100000
            or (key == "similarity_bits" and n > 64)
            or (key != "similarity_bits" and n < 1)
        ):
            raise ValueError(f"invalid detection setting {key}")
    d = p["detection"]
    if not 2 <= d["repetitions"] <= d["window"] + 1:
        raise ValueError("invalid repetition window")
    if any(v is not True for v in p["circuit_breaker"].values()):
        raise ValueError("breaker and reset authorization must remain enabled")
    perm = p["permissions"]
    caps = perm.keys() - {"commands"}
    if any(perm[k] not in ("approval_required", "deny") for k in caps):
        raise ValueError("invalid permission")
    if type(perm["commands"]) is not list:
        raise ValueError("commands must be a list")
    for cmd in perm["commands"]:
        if (
            not isinstance(cmd, dict)
            or cmd.keys() - {"argv", "capabilities", "validation"}
            or not {"argv", "capabilities"} <= cmd.keys()
            or type(cmd.get("validation", False)) is not bool
        ):
            raise ValueError("expected argv and capabilities")
        argv = cmd["argv"]
        if (
            not isinstance(argv, list)
            or not argv
            or not all(type(x) is str and x and "\0" not in x for x in argv)
        ):
            raise ValueError("invalid command")
        if not isinstance(cmd["capabilities"], list) or any(
            type(k) is not str or k not in caps for k in cmd["capabilities"]
        ):
            raise ValueError("invalid capability")
    return p
