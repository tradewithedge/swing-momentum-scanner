"""Capture or replay synthetic outcomes in a separate local SQLite database."""
import argparse
import base64
import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from historical_outcomes import HORIZONS, measure
from validation_data import canonical, checksum, utc
from validation_store import load_snapshot, verify as verify_signal


ROOT = Path(__file__).resolve().parent
POLICY = "P2G2_MEASUREMENT_POLICY.md"
FILES = (POLICY, "historical_outcomes.py", "historical_outcome_store.py",
         "validation_store.py", "validation_data.py", "scanner_core.py")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def code_identity():
    def git(*args):
        return subprocess.check_output(["git", "-c", "protocol.allow=never", *args], cwd=ROOT,
                                       env={**os.environ, "GIT_NO_LAZY_FETCH":"1"})
    sha = git("rev-parse", "HEAD").decode().strip()
    hashes = {}
    for name in FILES:
        data = (ROOT/name).read_bytes()
        if data != git("show", f"{sha}:{name}"):
            raise ValueError(f"Dirty calculation source: {name}")
        hashes[name] = digest(data)
    return dict(commit=sha, sources=hashes, policy_version="1.0", policy_hash=hashes[POLICY],
                calendar="XNYS", python=platform.python_version(), dependencies={
                    name:version(name) for name in ("exchange_calendars", "pandas", "numpy")})


def guarded(function, *args, **kwargs):
    """Install only in a disposable interpreter; even swallowed attempts fail the run."""
    attempts = []
    def guard(event, args):
        if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn")) or event == "os.system":
            attempts.append(event)
            raise RuntimeError("External access denied: " + event)
    sys.addaudithook(guard)
    result = function(*args, **kwargs)
    if attempts:
        raise RuntimeError("Offline operation attempted external access")
    return result


def calculate(snapshot, bundle, code):
    verify_signal(snapshot)
    reg = bundle["registration"]
    if reg["scope"] != "synthetic-engineering":
        raise ValueError("Historical qualification is outside Gates 1–4")
    cutoff = utc(reg["cutoff"])
    rows = {r["security_id"]:r for r in snapshot["output"]["signals"]}
    artifacts = bundle["artifacts"]
    if set(artifacts) != set(rows):
        raise ValueError("Require one ledger, including empty coverage, for every snapshot member")
    results = []
    for security, row in sorted(rows.items()):
        artifact = artifacts[security]
        raw = base64.b64decode(artifact["base64"], validate=True)
        if digest(raw) != artifact["sha256"]:
            raise ValueError("Original ledger byte checksum mismatch")
        data = json.loads(raw)
        if data["security_id"] != security or not data["source"] or not data["vintage"]:
            raise ValueError("Ledger provenance missing or mismatched")
        vintage_time = utc(data["available_at"])
        if vintage_time > cutoff:
            raise ValueError("Ledger vintage unavailable at the evidence cutoff")
        if not data.get("feed"):
            raise ValueError("Ledger requires declared feed")
        if utc(data["action_coverage"]["available_at"]) > vintage_time:
            raise ValueError("Action coverage postdates ledger vintage")
        if data.get("plan") and utc(data["plan"]["available_at"]) > vintage_time:
            raise ValueError("Plan evidence postdates ledger vintage")
        evidence = {}
        for key, field in (("bars","session"), ("actions","id"), ("aliases","id"),
                           ("terminal","id"), ("gaps","session")):
            items = data[key]
            for entry in items:
                if utc(entry["available_at"]) > vintage_time:
                    raise ValueError("Observation postdates ledger vintage")
                if entry.get("security_id",security) != security:
                    raise ValueError("Foreign security in source ledger")
            evidence[key] = checksum(sorted(items, key=lambda x: (x[field], canonical(x))))
        evidence.update(plan=checksum(data.get("plan")), action_coverage=checksum(data["action_coverage"]))
        for h in HORIZONS:
            coverage, price, trade = measure(snapshot, row, data, reg, h)
            for kind, output in (("price", price), ("trade", trade)):
                plan = data.get("plan") if kind == "trade" else None
                logical = dict(snapshot=snapshot["id"], security=security, horizon=h,
                               kind=kind, plan_id=plan.get("id") if plan else None)
                manifest = dict(logical=logical, signal_hash=snapshot["manifest"]["signal_hash"],
                                code=code, registration=reg, cutoff=cutoff.isoformat(),
                                artifact_hash=artifact["sha256"], source=data["source"],
                                vintage=data["vintage"], feed=data["feed"], evidence=evidence,
                                normalized_ohlc_hash=coverage["normalized_ohlc_hash"],
                                evidence_bundle_hash=checksum(dict(original=artifact["sha256"], groups=evidence)))
                body = dict(coverage=coverage, outcome=output)
                results.append(dict(id=checksum(manifest), manifest=manifest, body=body,
                                    result_hash=checksum(body)))
    return results


def offline(snapshot, bundle):
    code = code_identity()
    req = dict(snapshot=snapshot, bundle=bundle, code=code)
    proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker"],
                          input=canonical(req), capture_output=True)
    if proc.returncode:
        raise ValueError(proc.stderr.decode().strip())
    return json.loads(proc.stdout)


def check(record):
    if checksum(record["manifest"]) != record["id"] or checksum(record["body"]) != record["result_hash"]:
        raise ValueError("Outcome integrity failure")


def schema(con):
    con.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS inputs (id TEXT PRIMARY KEY, data BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS outcomes (id TEXT PRIMARY KEY, logical TEXT NOT NULL,
          record BLOB NOT NULL, inputs TEXT NOT NULL REFERENCES inputs(id), recorded TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS outcome_key ON outcomes(logical);
        CREATE TABLE IF NOT EXISTS corrections (child TEXT PRIMARY KEY REFERENCES outcomes(id),
          parent TEXT NOT NULL REFERENCES outcomes(id), reason TEXT NOT NULL, vintage TEXT NOT NULL,
          recorded TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS quarantine (id TEXT, attempted BLOB, recorded TEXT);
    """)


def capture(source, dest, snapshot_id, bundle, parents=None, reason=None):
    if Path(source).resolve() == Path(dest).resolve() or (
            Path(dest).exists() and Path(source).samefile(dest)):
        raise ValueError("Separate outcome database required")
    snapshot = load_snapshot(source, snapshot_id)
    records = offline(snapshot, bundle)
    request = dict(snapshot=snapshot, bundle=bundle)
    input_id = checksum(request)
    parents = parents or {}
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(dest, timeout=30) as con:
        schema(con)
        con.execute("BEGIN IMMEDIATE")
        con.execute("INSERT OR IGNORE INTO inputs VALUES(?,?)", (input_id, canonical(request)))
        keys = set()
        for rec in records:
            check(rec)
            identity = rec["id"]
            key = checksum(rec["manifest"]["logical"])
            keys.add(key)
            blob = canonical(rec)
            old = con.execute("SELECT record FROM outcomes WHERE id=?", (identity,)).fetchone()
            if old:
                if old[0] != blob:
                    con.rollback()
                    con.execute("INSERT INTO quarantine VALUES(?,?,?)", (identity, blob, now))
                    con.commit()
                    raise ValueError("Conflicting outcome quarantined")
                if key in parents:
                    link = con.execute("SELECT parent,reason FROM corrections WHERE child=?",
                                       (identity,)).fetchone()
                    if link != (parents[key],reason):
                        raise ValueError("Conflicting correction history")
                continue
            exists = con.execute("SELECT 1 FROM outcomes WHERE logical=?", (key,)).fetchone()
            parent = parents.get(key)
            if exists or parent:
                if not reason or not con.execute("SELECT 1 FROM outcomes WHERE id=? AND logical=?",
                                                 (parent,key)).fetchone():
                    raise ValueError("Revision requires exact parent and correction reason")
            con.execute("INSERT INTO outcomes VALUES(?,?,?,?,?)", (identity,key,blob,input_id,now))
            if parent:
                con.execute("INSERT INTO corrections VALUES(?,?,?,?,?)",
                            (identity,parent,reason,rec["manifest"]["vintage"],now))
        if parents.keys() - keys:
            raise ValueError("Correction parent outside logical scope")
    return [r["id"] for r in records]


def restore(database, identity, as_of=None):
    with sqlite3.connect(Path(database).resolve().as_uri()+"?mode=ro", uri=True) as con:
        row = con.execute("""SELECT record,inputs,data,recorded FROM outcomes
            JOIN inputs ON inputs.id=outcomes.inputs WHERE outcomes.id=?""", (identity,)).fetchone()
    if row is None or (as_of and utc(row[3]) > utc(as_of)):
        raise KeyError(identity)
    record, request = json.loads(row[0]), json.loads(row[2])
    check(record)
    if record["id"] != identity or checksum(request) != row[1]:
        raise ValueError("Stored identity or input checksum mismatch")
    return record, request


def verify_outcome(database, identity, as_of=None):
    record, request = restore(database, identity, as_of)
    if record["manifest"]["code"] != code_identity():
        raise ValueError("Replay requires original calculation checkout and dependencies")
    candidates = offline(request["snapshot"], request["bundle"])
    if record not in candidates:
        raise ValueError("Offline replay mismatch")
    return identity


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cap = sub.add_parser("capture")
    for name in ("source","database","snapshot","bundle"):
        cap.add_argument(name)
    cap.add_argument("--parents", help="JSON map of logical-key hashes to exact prior IDs")
    cap.add_argument("--reason")
    verify = sub.add_parser("verify")
    verify.add_argument("database")
    verify.add_argument("id")
    verify.add_argument("--as-of")
    opts = parser.parse_args()
    if opts.command == "verify":
        print(verify_outcome(opts.database, opts.id, opts.as_of))
    else:
        parents = json.loads(Path(opts.parents).read_bytes()) if opts.parents else None
        ids = capture(opts.source, opts.database, opts.snapshot,
                      json.loads(Path(opts.bundle).read_bytes()), parents, opts.reason)
        print(json.dumps(ids))


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        request = json.load(sys.stdin)
        sys.stdout.buffer.write(canonical(guarded(calculate, **request)))
    else:
        cli()
