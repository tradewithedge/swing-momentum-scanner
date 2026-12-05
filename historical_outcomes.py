"""Offline P2G.2 synthetic outcome measurement, independent of scanner decisions."""
from datetime import date
from decimal import Decimal
from fractions import Fraction

import exchange_calendars as xcals

from validation_data import checksum, utc


HORIZONS = (5, 10, 20)
FIELDS = ("open", "high", "low", "close")


def number(value):
    if type(value) not in (str, int):
        raise ValueError("Supply exact decimal strings or integers")
    dec = Decimal(value)
    if not dec.is_finite() or dec <= 0:
        raise ValueError("Expected a finite positive price or ratio")
    return Fraction(dec)


def fixed(value):
    # Fraction.__round__ implements exact ties-to-even, including negative ties.
    scaled = round(value * 10**12)
    whole, part = divmod(abs(scaled), 10**12)
    return f"{'-' if scaled < 0 else ''}{whole}.{part:012d}"


def calendar_window(signal_session):
    cal = xcals.get_calendar("XNYS")
    first = cal.next_session(signal_session)
    labels = cal.sessions_window(first, 20)
    return cal, [s.date().isoformat() for s in labels]


def partition(registration, signal, endpoint):
    previous = None
    label = "OUTSIDE_SPLIT"
    for name in ("development", "validation", "holdout"):
        start, end = registration[name]
        date.fromisoformat(start)
        date.fromisoformat(end)
        if start > end or (previous and start <= previous):
            raise ValueError("Overlapping or unordered registered intervals")
        previous = end
        if start <= signal <= endpoint <= end:
            label = "SEALED_HOLDOUT" if name == "holdout" else name
    return label


def normalize(cal, days, evidence, cutoff):
    """Consume a single versioned ledger of raw USD regular-session observations."""
    bars = {}
    actions = {}
    identifiers = set()
    for bar in evidence["bars"]:
        day = bar["session"]
        if day not in days or utc(bar["available_at"]) > cutoff:
            continue
        close = cal.session_close(day)
        if utc(bar["timestamp"]) != close or utc(bar["available_at"]) < close:
            raise ValueError("Bar identity or availability contradicts exchange close")
        if day in bars:
            raise ValueError("Duplicate bar in one vintage")
        bars[day] = bar

    for action in evidence["actions"]:
        day = action["session"]
        if day not in days or utc(action["available_at"]) > cutoff:
            continue
        if not action["id"] or action["id"] in identifiers:
            raise ValueError("Duplicate or empty corporate-action ID")
        identifiers.add(action["id"])
        actions.setdefault(day, []).append(action)

    gaps = {}
    for entry in evidence["gaps"]:
        if entry["session"] in days and utc(entry["available_at"]) <= cutoff:
            gaps[entry["session"]] = entry["reason"]
    for collection in ("aliases", "terminal"):
        for entry in evidence[collection]:
            day = entry["session"]
            if day in days and utc(entry["available_at"]) <= cutoff:
                if collection == "terminal" or entry.get("one_to_one_verified") is not True:
                    actions.setdefault(day, []).append({"kind": "terminal" if collection == "terminal"
                                                       else "unverified_alias"})

    coverage = evidence["action_coverage"]
    covered = coverage["verified"] is True and utc(coverage["available_at"]) <= cutoff
    factor = Fraction(1)
    opening_ratio = Fraction(1)
    prices, reasons = {}, {}
    interrupted = None
    for day in days:
        events = actions.get(day, [])
        if sum(event["kind"] == "split" for event in events) > 1:
            raise ValueError("Ambiguous split events on a single effective date")
        for event in events:
            kind = event["kind"]
            if kind == "split":
                if utc(event["effective_at"]) != cal.session_open(day):
                    interrupted = "intraday_split"
                    continue
                ratio = number(event["new_shares"]) / number(event["old_shares"])
                if day == days[0]:
                    opening_ratio *= ratio
                else:
                    factor *= ratio
            elif kind == "dividend":
                continue
            elif kind == "rename" and event.get("one_to_one_verified") is True:
                continue
            else:
                interrupted = kind
        if not covered or not coverage["start"] <= day <= coverage["end"]:
            interrupted = "unverified_action_coverage"
        bar = bars.get(day)
        if interrupted:
            reasons[day] = interrupted
        elif day in gaps:
            reasons[day] = gaps[day]
        elif bar is None:
            reasons[day] = "missing_bar"
        elif (bar.get("basis"), bar.get("currency"), bar.get("market_session")) != (
                "as_traded", "USD", "regular"):
            reasons[day] = "unqualified_price_basis"
        elif any(bar.get(k) is None for k in FIELDS):
            reasons[day] = "missing_ohlc"
        else:
            values = tuple(number(bar[k]) * factor for k in FIELDS)
            op, hi, lo, cl = values
            if not lo <= min(op, cl) <= max(op, cl) <= hi:
                raise ValueError("Invalid OHLC geometry")
            prices[day] = values
    return prices, reasons, opening_ratio, sorted(bars)


def excursions(direction, ref, low, high, unit):
    favorable, adverse = ((high-ref, low-ref) if direction == "LONG"
                          else (ref-low, ref-high))
    return fixed(max(0, favorable)/unit), fixed(min(0, adverse)/unit)


def descriptive(days, prices, direction):
    ref = prices[days[0]][0]
    raw = (prices[days[-1]][3] - ref) / ref
    result = dict(status="RESOLVED", raw_return=fixed(raw), signed_return=None,
                  mfe=None, mae=None)
    if direction in ("LONG", "SHORT"):
        result["signed_return"] = fixed(raw if direction == "LONG" else -raw)
        low = min(prices[d][2] for d in days)
        high = max(prices[d][1] for d in days)
        result["mfe"], result["mae"] = excursions(direction, ref, low, high, ref)
    return result


def signal_direction(scanner):
    words = str(scanner.get("Setup", "")).upper().split()
    directions = set(words).intersection(("LONG", "SHORT"))
    return next(iter(directions)) if len(directions) == 1 else None


def modeled(days, prices, reasons, immature, plan, row, snapshot, ratio):
    scanner = row.get("scanner") or {}
    missing = {"status": "NO_VERIFIED_PLAN"}
    if not plan:
        return missing
    if (plan["snapshot_id"] != snapshot["id"] or plan["security_id"] != row["security_id"]
            or utc(plan["available_at"]) > utc(snapshot["manifest"]["decision_cutoff_utc"])
            or plan["direction"] not in ("LONG", "SHORT")
            or any(plan.get(k) is not True for k in ("price_clear", "event_clear", "stop_clear"))
            or scanner.get("Price Data Block") is not False
            or scanner.get("Action") != "VERIFY EVENT + STOP"
            or scanner.get("Price Entry Gate Pass") is not True
            or plan["direction"] != signal_direction(scanner)
            or not row.get("event_assessment")
            or row["event_assessment"].get("block") is not False
            or row["event_assessment"].get("certainty") not in ("CONFIRMED","CORROBORATED")):
        return missing
    if (plan["order"] != "S1_OPEN" or plan["basis"] != "S0_RAW" or not plan.get("id")
            or plan.get("additional_constraints")):
        return {"status": "UNSUPPORTED_PLAN"}
    if days[0] not in prices:
        return {"status": "PENDING" if immature else "CENSORED"}
    direction = plan["direction"]
    sign = 1 if direction == "LONG" else -1
    ref = prices[days[0]][0]
    bottom, top, stop, target = (number(plan[k])/ratio for k in ("min","max","stop","target"))
    if bottom > top:
        return {"status": "UNSUPPORTED_PLAN"}
    if not bottom <= ref <= top:
        return {"status": "NO_FILL"}
    risk = sign*(ref-stop)
    if risk <= 0 or sign*(target-ref) <= 0 or risk/ref > Fraction(1,10):
        return {"status": "UNSUPPORTED_PLAN"}
    low = high = ref
    for i, day in enumerate(days):
        if day in reasons:
            return {"status": "PENDING" if immature else "CENSORED"}
        op, hi, lo, cl = prices[day]
        low, high = min(low, op), max(high, op)
        if i and (sign*(op-stop) <= 0 or sign*(op-target) >= 0):
            price, cause = op, "OPEN_GAP"
        else:
            stop_hit = lo <= stop if sign == 1 else hi >= stop
            target_hit = hi >= target if sign == 1 else lo <= target
            if stop_hit and target_hit:
                return {"status":"AMBIGUOUS", "session":day, "cause":"both_touched"}
            if stop_hit or target_hit:
                price, cause = (stop, "STOP") if stop_hit else (target, "TARGET")
            else:
                low, high = min(low, lo), max(high, hi)
                if i != len(days)-1:
                    continue
                price, cause = cl, "HORIZON"
        low, high = min(low, price), max(high, price)
        mfe, mae = excursions(direction, ref, low, high, risk)
        uncertain = None
        if cause == "STOP" and ((sign == 1 and hi > high) or (sign == -1 and lo < low)):
            mfe, uncertain = None, "intraday_order"
        if cause == "TARGET" and ((sign == 1 and lo < low) or (sign == -1 and hi > high)):
            mae, uncertain = None, "intraday_order"
        return dict(status="RESOLVED", session=day, exit_reason=cause,
                    realized_r=fixed(sign*(price-ref)/risk), mfe_r=mfe, mae_r=mae,
                    excursion_reason=uncertain)
    raise AssertionError("Empty outcome window")


def measure(snapshot, row, evidence, registration, horizon):
    if horizon not in HORIZONS or evidence["security_id"] != row["security_id"]:
        raise ValueError("Invalid horizon or evidence security")
    manifest = snapshot["manifest"]
    signal = manifest["signal_session"]
    cal, all_days = calendar_window(signal)
    days = all_days[:horizon]
    cutoff = utc(registration["cutoff"])
    if cutoff < utc(manifest["decision_cutoff_utc"]):
        raise ValueError("Evidence cutoff precedes signal")
    split = partition(registration, signal, days[-1])
    prices, reasons, ratio, observed = normalize(cal, days, evidence, cutoff)
    immature = cutoff < cal.session_close(days[-1])
    # Fractions stay exact even for reverse splits that yield repeating decimals.
    normalized_hash = checksum({day:[str(value) for value in values]
                                for day, values in prices.items()})
    metadata = dict(normalized_ohlc_hash=normalized_hash, expected=days, observed=observed, missing=sorted(set(days)-set(observed)),
                    issues=reasons, last_verified=max(prices, default=None), partition=split)
    gate = None
    if split in ("OUTSIDE_SPLIT","SEALED_HOLDOUT"):
        gate = split
    elif utc(manifest["decision_cutoff_utc"]) >= cal.session_open(days[0]):
        gate = "LATE_SIGNAL"
    status = gate or ("PENDING" if immature else "CENSORED" if reasons else None)
    scanner = row.get("scanner") or {}
    direction = signal_direction(scanner)
    path = {"status":status} if status else descriptive(days, prices, direction)
    trade = ({"status":gate} if gate else
             modeled(days, prices, reasons, immature, evidence.get("plan"), row, snapshot, ratio))
    return metadata, dict(raw_return=None, signed_return=None, mae=None, mfe=None) | path, (
        dict(realized_r=None, mae_r=None, mfe_r=None) | trade)
