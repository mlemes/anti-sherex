"""Operator CLI. Never hand state access or reset credentials to an agent."""

import argparse
import getpass
import json
import sys
from pathlib import Path

import yaml

from .adapters.codex import hook
from .policy import policy, read
from .progress import digest
from .runner import authorized, execute
from .supervisor import Blocked, Supervisor


def run(s, args):
    p = s.policy()
    if args.policy and policy(read(args.policy)) != p:
        raise Blocked("policy differs from pinned task policy")
    argv = args.argv
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not authorized(argv, p["permissions"]):
        raise Blocked("command unavailable or missing exact approval")
    ticket = s.reserve(argv, agent=args.agent)
    rc = 125
    try:
        rc = execute(argv, p["permissions"], s.remaining(ticket))
    finally:
        validation = any(
            c["argv"] == argv and c.get("validation")
            for c in p["permissions"]["commands"]
        )
        evidence = {"milestone": digest(argv)} if rc == 0 and validation else None
        s.finish(ticket, success=rc == 0, error=f"exit {rc}", evidence=evidence)
    return {"exit": rc, "status": s.status()}, (rc if 0 <= rc <= 255 else 1)


def dispatch(args):
    if args.action == "init":
        s = Supervisor.create(
            args.root, args.task, read(args.policy) if args.policy else None
        )
        if sys.stdout.isatty():
            print("Store this one-time reset credential privately.", file=sys.stderr)
        return {"task": args.task, "reset_secret": s.secret}, 0
    if args.action == "hook":
        try:
            return hook(Supervisor(args.root, args.task)), 0
        except ValueError:
            return hook(None), 0
    s = Supervisor(args.root, args.task)
    match args.action:
        case "run":
            return run(s, args)
        case "report":
            return s.report(), 0
        case "reset":
            secret = (
                getpass.getpass("Reset secret: ")
                if sys.stdin.isatty()
                else sys.stdin.readline().strip()
            )
            s.reset(secret)
        case "expire":
            s.expire()
        case "spawn":
            return {"agent": s.spawn(args.agent)}, 0
        case "retire":
            s.retire(args.agent)
        case "doctor":
            policy(s.policy())
            return {
                "ledger": "ok",
                "policy": "ok",
                "state": s.status()["state"],
                "sandbox": "not verified",
            }, 0
    return s.status(), 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.home() / ".anti-sherex")
    parser.add_argument("--task", required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in (
        "init",
        "run",
        "status",
        "report",
        "doctor",
        "reset",
        "spawn",
        "retire",
        "expire",
        "hook",
    ):
        cmd = sub.add_parser(name)
        if name in ("init", "run"):
            cmd.add_argument("--policy", type=Path)
        if name in ("spawn", "retire", "run"):
            cmd.add_argument("--agent", default="root")
        if name == "run":
            cmd.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        result, code = dispatch(args)
    except Blocked as exc:
        result, code = (
            {
                "blocked": str(exc),
                "help": "Inspect report and verify private task state and permissions.",
            },
            3,
        )
    except FileExistsError:
        result, code = {"error": "Task exists. Reopen it or select a new task id."}, 2
    except (OSError, yaml.YAMLError, ValueError, EOFError, RecursionError):
        result, code = (
            {"error": "Check task id, policy syntax, paths and executable."},
            2,
        )
    print(json.dumps(result))
    return code
