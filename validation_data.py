"""Offline completed-session evidence selection and scanner replay.

The public replay entry point runs in a dedicated interpreter with network access
denied. All inputs are JSON data. See VALIDATION_PLAN.md for the bundle contract.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path
from typing import TypedDict

import exchange_calendars as xcals
import pandas as pd

from scanner_core import calculate_record, calculate_regime, classify_earnings_event, classify_confidence, rank_records, sanitize_ohlcv


PROXIES = ("SPY", "QQQ", "IWM", "^VIX")
FIELDS = ("Open", "High", "Low", "Close", "Volume")
CLASSES = {"POINT_IN_TIME", "RECONSTRUCTED", "UNKNOWN"}


class ReplayContext(TypedDict):
    signal_session: str
    decision_cutoff_utc: str
    source_commit: str
    universe_id: str
    history_start: str
    configuration: dict


class Evidence(TypedDict):
    available_at: str
    retrieved_at: str
    source: str
    evidence: str


class BarEvidence(Evidence):
    security_id: str
    session: str
    timestamp: str
    timestamp_kind: str
    provider: str
    feed: str
    adjustment_basis: str
    adjustment_vintage: str
    adjustment_source: str
    adjustment_available_at: str
    Open: float
    High: float
    Low: float
    Close: float
    Volume: float


class UniverseMembership(Evidence):
    security_id: str
    ticker: str
    universe_id: str
    effective_from: str
    company: str
    sector: str
    status: str


class EventEvidence(Evidence):
    security_id: str
    certainty: str
    metadata: dict


class SignalRow(TypedDict):
    security_id: str
    ticker: str | None
    coverage_reason: str | None
    candidate_quality: str | None
    entry_quality: str | None
    scanner: dict | None


class SnapshotManifest(ReplayContext):
    schema: int
    engine_key: str
    app_build: str
    dependencies: dict
    input_checksums: dict
    coverage: dict
    evidence: dict
    point_in_time_eligible: bool
    signal_hash: str


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def checksum(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def utc(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tz is None:
        raise ValueError("Evidence times require an explicit timezone")
    return stamp.tz_convert("UTC")


def selected_versions(rows, key, cutoff, eligible):
    """Resolve revisions before hashing. A conflicting equal vintage is ambiguous."""
    chosen = {}
    for row in rows:
        if not eligible(row):
            continue
        known = utc(row["available_at"])
        if known > cutoff:
            continue
        retrieved = utc(row["retrieved_at"])
        if retrieved < known:
            raise ValueError("Retrieval precedes the claimed evidence availability")
        if row["evidence"] not in CLASSES or not row["source"]:
            raise ValueError("Invalid evidence classification or source")
        identity = key(row)
        prior = chosen.get(identity)
        if prior is None or known > utc(prior["available_at"]):
            chosen[identity] = row
        elif known == utc(prior["available_at"]) and canonical(row) != canonical(prior):
            raise ValueError(f"Conflicting evidence for {identity}")
    return [chosen[k] for k in sorted(chosen)]


def replay(bundle):
    """Execute in a clean process; return a JSON-serializable snapshot."""
    root = Path(__file__).resolve().parent
    sha = bundle["context"]["source_commit"]
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Full scanner source SHA required")
    for name in ("app.py", "scanner_core.py", "validation_data.py"):
        expected = subprocess.run(["git", "show", f"{sha}:{name}"], cwd=root, capture_output=True,
                                  env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""})
        if expected.returncode or expected.stdout != (root / name).read_bytes():
            raise ValueError(f"Source commit differs from the replay checkout: {name}")
    process = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker"],
                             input=canonical(bundle), capture_output=True)
    if process.returncode:
        raise ValueError(process.stderr.decode().strip())
    return json.loads(process.stdout)


def _calculate(bundle):
    context = bundle["context"]
    if set(context) != set(ReplayContext.__annotations__):
        raise ValueError("Missing or unexpected ReplayContext fields")
    day = context["signal_session"]
    cutoff = utc(context["decision_cutoff_utc"])
    start = context["history_start"]
    cal = xcals.get_calendar("XNYS")
    if not re.fullmatch(r"[0-9a-f]{40}", context["source_commit"]):
        raise ValueError("Full scanner source SHA required")
    if not cal.is_session(day) or start > day or not context["universe_id"]:
        raise ValueError("Invalid replay session, history window or universe")
    expected = cal.date_to_session(cutoff.tz_convert("America/New_York").date(), direction="previous")
    buffer = pd.Timedelta(minutes=120)
    if cutoff < cal.session_close(expected) + buffer:
        expected = cal.previous_session(expected)
    if expected != pd.Timestamp(day):
        raise ValueError("Session does not match the latest published XNYS close")
    sessions = cal.sessions_in_range(start, day)
    valid_dates = set(sessions.strftime("%Y-%m-%d"))
    recent = cal.sessions_in_range(expected-pd.Timedelta(days=45), expected)[-14:]
    roster = selected_versions(bundle["rosters"], lambda r: r["universe_id"], cutoff,
                               lambda r: r["universe_id"] == context["universe_id"] and r["session"] == day)
    members = selected_versions(bundle["members"], lambda r: (r["security_id"], r["effective_from"]), cutoff,
                                lambda r: r["universe_id"] == context["universe_id"] and r["effective_from"] <= day)
    # Membership announcements can overlap; the latest effective interval wins.
    latest_members = {r["security_id"]: r for r in members}
    active = [r for r in latest_members.values() if not r.get("effective_to") or day < r["effective_to"]]
    ids = {r["security_id"] for r in active}
    if len({r["ticker"] for r in active}) != len(ids):
        raise ValueError("Ambiguous ticker aliases in effective membership")
    if not isinstance(context["configuration"], dict):
        raise ValueError("Replay configuration must be explicit")
    bars = selected_versions(bundle["bars"], lambda r: (r["security_id"], r["session"]), cutoff,
                             lambda r: start <= r["session"] <= day and r["security_id"] in ids.union(PROXIES))
    events = selected_versions(bundle["events"], lambda r: r["security_id"], cutoff,
                               lambda r: r["security_id"] in ids)
    inputs = dict(context=context, rosters=roster, members=members, bars=bars, events=events)
    event_map = {r["security_id"]: r for r in events}
    by_id = {}
    for r in bars:
        if r["session"] not in valid_dates or not r["provider"] or not r["feed"]:
            raise ValueError("Invalid bar session or missing provider/feed")
        if r["timestamp_kind"] == "session_label":
            if r["timestamp"] != r["session"]:
                raise ValueError("Ambiguous daily session label")
        elif r["timestamp_kind"] == "exchange_close":
            if utc(r["timestamp"]) != cal.session_close(r["session"]):
                raise ValueError("Bar close timestamp mismatch")
        else:
            raise ValueError("Unknown bar timestamp convention")
        if utc(r["available_at"]) < cal.session_close(r["session"]):
            raise ValueError("Completed bar cannot precede its session close")
        by_id.setdefault(r["security_id"], []).append(r)
    prices, reasons = {}, {}
    for symbol, evidence in by_id.items():
        frame = pd.DataFrame([{"Date": pd.Timestamp(r["session"]), **{k:r[k] for k in FIELDS}} for r in evidence])
        if len({r.get("adjustment_basis") for r in evidence}) > 1:
            reasons[symbol] = "mixed_adjustment_basis"
            continue
        cleaned = sanitize_ohlcv(frame)
        if len(cleaned) != len(frame) or cleaned.Volume.isna().any():
            reasons[symbol] = "invalid_ohlcv"
        elif cleaned.Date.iloc[-1] != expected:
            reasons[symbol] = "stale"
        elif len(cleaned) < (1 if symbol == "^VIX" else 126):
            reasons[symbol] = "insufficient_history"
        else:
            prices[symbol] = cleaned
    regime = calculate_regime(prices)
    if pd.isna(regime["vix"]):
        regime["vix"] = None
    records, signals = [], {}
    for m in active:
        symbol = m["security_id"]
        state = m["status"]
        if state not in {"listed", "missing", "delisted", "suspended", "unavailable"}:
            raise ValueError("Unknown member status")
        reason = state if state != "listed" else reasons.get(symbol)
        if symbol not in prices and reason is None:
            reason = "missing"
        event = event_map.get(symbol)
        signal: SignalRow = {"security_id": symbol, "ticker": m["ticker"], "coverage_reason": reason,
                  "event": event, "event_state": event["certainty"] if event else "UNKNOWN",
                  "candidate_quality": None, "entry_quality": None, "scanner": None}
        if event and event["certainty"] not in {"CONFIRMED","CORROBORATED","ESTIMATED","ESTIMATE_WINDOW","UNKNOWN","CONFLICT"}:
            raise ValueError("Unknown event certainty")
        metadata = dict(event.get("metadata", {}), earnings_certainty=event["certainty"]) if event else {}
        evaluation = classify_earnings_event(metadata, day)
        signal["event_assessment"] = {k:evaluation[k] for k in ("state","block","certainty","confidence")}
        signals[symbol] = signal
        if reason:
            continue
        frame = prices[symbol]
        missing = recent.difference(pd.DatetimeIndex(frame.Date)).tolist()
        confidence = classify_confidence(True, "", True, "", missing, "exchange_calendars/XNYS")
        record = calculate_record(m["ticker"], m["company"], m["sector"], frame, confidence)
        record["security_id"] = symbol
        records.append(record)
    ranked = rank_records(pd.DataFrame(records), prices.get("SPY", pd.DataFrame()), regime)
    for r in json.loads(ranked.to_json(orient="records", date_format="iso", double_precision=15)):
        signals[r["security_id"]].update(candidate_quality=r["Candidate Quality"],
                                         entry_quality=r["Entry Quality"], scanner=r)
    declared = roster[0]["security_ids"] if roster else []
    complete = bool(roster and roster[0]["complete"] is True and set(declared) == ids and len(declared) == len(ids))
    if roster and set(declared) - ids:
        for symbol in sorted(set(declared) - ids):
            signals[symbol] = dict(security_id=symbol, ticker=None, coverage_reason="missing_membership",
                                   candidate_quality=None, entry_quality=None, scanner=None,
                                   event=None, event_state="UNKNOWN")
    coverage = {"membership_complete": complete, "requested": len(signals), "ranked": len(records),
                "missing_proxies": [p for p in PROXIES if p not in prices],
                "reasons": {k:v["coverage_reason"] for k,v in signals.items() if v["coverage_reason"]}}
    coverage["rank_usable"] = sum(not r["Price Data Block"] for r in records)
    coverage["ranking_complete"] = bool(records and complete and len(records) == len(signals)
                                         and not coverage["missing_proxies"] and len(prices["SPY"]) >= 127
                                         and all(not r["Price Data Block"] for r in records))
    if roster and set(declared) != ids:
        coverage["membership_complete"] = False
    def quality(rows):
        levels = {r["evidence"] for r in rows}
        if not levels or "UNKNOWN" in levels:
            return "UNKNOWN"
        return "RECONSTRUCTED" if "RECONSTRUCTED" in levels else "POINT_IN_TIME"
    bar_class = quality(bars)
    if any(r.get("adjustment_vintage") != "POINT_IN_TIME" or not r.get("adjustment_available_at")
           or utc(r["adjustment_available_at"]) > cutoff or not r.get("adjustment_basis")
           or not r.get("adjustment_source") for r in bars):
        bar_class = "RECONSTRUCTED" if bar_class != "UNKNOWN" else bar_class
    evidence = {"bars": bar_class, "membership": quality(members+roster) if complete else "UNKNOWN",
                "events": quality(events) if events and set(event_map) == ids and
                all(signals[k]["event_assessment"]["certainty"] not in {"UNKNOWN","CONFLICT"} for k in ids) else "UNKNOWN"}
    manifest: SnapshotManifest = {**context, "schema": 1, "calendar": "XNYS", "dependencies": {
        p:version(p) for p in ("exchange_calendars","numpy","pandas")},
        "publication_buffer_minutes":120, "session_close_utc":cal.session_close(day).isoformat(),
        "engine_key":"v7.4.5-P2C-FREEZE", "app_build":"v7.13.0-P2G1-VALIDATION-FOUNDATION",
        "core_sha256":hashlib.sha256(Path(__file__).with_name("scanner_core.py").read_bytes()).hexdigest(),
        "input_checksums":{k:checksum(v) for k,v in inputs.items()},
        "coverage":coverage, "evidence":evidence,
        "point_in_time_eligible": coverage["ranking_complete"] and all(v=="POINT_IN_TIME" for v in evidence.values())}
    output = {"market_regime": regime, "signals": [signals[k] for k in sorted(signals)]}
    manifest["signal_hash"] = checksum(output)
    return {"id":checksum(manifest), "manifest":manifest, "inputs":inputs, "output":output}


def worker(bundle):
    attempted = []
    def deny(event, args):
        if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn")) or event == "os.system":
            attempted.append(event)
            raise RuntimeError(f"Offline replay denied {event}")
    sys.addaudithook(deny)
    result = _calculate(bundle)
    if attempted:
        raise RuntimeError("Replay attempted external access")
    return result


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit("Use validation_store.py to capture or verify a bundle.")
    sys.stdout.buffer.write(canonical(worker(json.load(sys.stdin))))
