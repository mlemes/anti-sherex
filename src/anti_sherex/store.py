"""One private SQLite ledger per task. Only the trusted host can access this tree."""

import hashlib
import json
import os
import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from time import time


class Blocked(RuntimeError):
    """The operation was refused by policy or state could not be trusted."""


def task_path(root, task):
    if not isinstance(task, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", task
    ):
        raise ValueError("invalid task id")
    return Path(root).absolute() / task


def regular(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise Blocked("unsafe state file")
    return st


def directory(path):
    if not path.is_dir() or path.is_symlink() or path.resolve() != path:
        raise Blocked("unsafe task path")
    if os.name == "posix":
        st = path.stat()
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise Blocked("state directories must be private (0700)")


def encode(s):
    data = json.dumps(s, allow_nan=False, separators=(",", ":"))
    return data, hashlib.sha256(data.encode()).digest()


def initialize(path, s):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory(path.parent)
    path.mkdir(mode=0o700)
    (path / "artifacts").mkdir(mode=0o700)
    (path / "audit.jsonl").touch(mode=0o600, exist_ok=False)
    db = path / "ledger.sqlite"
    db.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute(
            "CREATE TABLE ledger (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT, checksum BLOB)"
        )
        conn.execute(
            "CREATE TABLE events (offset INTEGER PRIMARY KEY, line BLOB NOT NULL)"
        )
        conn.execute("INSERT INTO ledger VALUES (1,?,?)", encode(s))


def export_events(conn, audit):
    """Replay committed records, including any partial final write, under the writer lock."""
    size = regular(audit).st_size
    with audit.open("ab") as out:
        for offset, line in conn.execute(
            "SELECT offset,line FROM events WHERE offset+length(line)>? ORDER BY offset",
            (size,),
        ):
            if offset > size:
                raise Blocked("audit gap")
            out.write(line[size - offset :])
            size = offset + len(line)
    return size


@contextmanager
def transaction(path, event):
    try:
        directory(path.parent)
        directory(path)
        directory(path / "artifacts")
        db = path / "ledger.sqlite"
        audit = path / "audit.jsonl"
        regular(db)
        regular(audit)
        for suffix in ("-journal", "-wal", "-shm"):
            if Path(str(db) + suffix).is_symlink():
                raise Blocked("unsafe journal path")
        with (
            closing(
                sqlite3.connect(db.as_uri() + "?mode=rw", uri=True, timeout=10)
            ) as conn,
            conn,
        ):
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.execute("BEGIN IMMEDIATE")
            offset = export_events(conn, audit)
            row = conn.execute("SELECT data,checksum FROM ledger WHERE id=1").fetchone()
            if not row or hashlib.sha256(row[0].encode()).digest() != row[1]:
                raise Blocked("ledger integrity failure")
            s = json.loads(row[0])
            if s["task"] != path.name or s["version"] != 1:
                raise Blocked("wrong task or version")
            now = time()
            yield s, now
            data, checksum = encode(s)
            if data == row[0]:
                return
            if (
                conn.execute(
                    "UPDATE ledger SET data=?,checksum=? WHERE id=1", (data, checksum)
                ).rowcount
                != 1
            ):
                raise Blocked("ledger write failed")
            record = {
                k: s[k]
                for k in (
                    "state",
                    "tool_calls",
                    "screenshots",
                    "storage",
                    "tokens",
                    "cost",
                    "failures",
                    "reason",
                    "progress",
                )
            }
            record.update(event=event, time=now)
            conn.execute(
                "INSERT INTO events VALUES (?,?)",
                (offset, (json.dumps(record) + "\n").encode()),
            )
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            export_events(conn, audit)
    except (
        OSError,
        sqlite3.Error,
        KeyError,
        json.JSONDecodeError,
        AttributeError,
    ) as exc:
        raise Blocked("state unavailable or damaged") from exc
