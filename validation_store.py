"""Immutable SQLite validation archive. Run 'python validation_store.py --help'."""
import argparse
import json
import sqlite3
from pathlib import Path

from validation_data import canonical, checksum, replay


def verify(snapshot):
    manifest = snapshot["manifest"]
    if (checksum(manifest) != snapshot["id"] or checksum(snapshot["output"]) != manifest["signal_hash"]
            or {k:checksum(v) for k,v in snapshot["inputs"].items()} != manifest["input_checksums"]):
        raise ValueError("Snapshot checksum mismatch")


def save_snapshot(database, snapshot, supersedes=None):
    verify(snapshot)
    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            id TEXT PRIMARY KEY, manifest BLOB NOT NULL, inputs BLOB NOT NULL, output BLOB NOT NULL,
            supersedes TEXT REFERENCES snapshots(id))""")
        conn.execute("BEGIN IMMEDIATE")
        values = tuple(canonical(snapshot[k]) for k in ("manifest","inputs","output"))
        existing = conn.execute("SELECT manifest,inputs,output FROM snapshots WHERE id=?",
                                (snapshot["id"],)).fetchone()
        if existing is None:
            conn.execute("INSERT INTO snapshots VALUES(?,?,?,?,?)", (snapshot["id"], *values, supersedes))
        elif existing != values:
            raise ValueError("Conflicting archived payload")
    return snapshot["id"]


def load_snapshot(database, identity):
    with sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro", uri=True) as conn:
        row = conn.execute("SELECT manifest,inputs,output FROM snapshots WHERE id=?", (identity,)).fetchone()
    if row is None:
        raise KeyError(identity)
    result = {"id":identity, **dict(zip(("manifest","inputs","output"), map(json.loads,row)))}
    verify(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--capture", metavar="BUNDLE_JSON")
    group.add_argument("--verify", metavar="SNAPSHOT_ID")
    group.add_argument("--export", metavar="SNAPSHOT_ID")
    parser.add_argument("--supersedes")
    args = parser.parse_args()
    if args.capture:
        result = replay(json.loads(Path(args.capture).read_bytes()))
        print(save_snapshot(args.database, result, args.supersedes))
    else:
        result = load_snapshot(args.database, args.verify or args.export)
        if args.verify:
            if replay(result["inputs"]) != result:
                raise ValueError("Fresh-process replay differs from archive")
            print(result["id"], result["manifest"]["signal_hash"])
        else:
            print(canonical(result).decode())
