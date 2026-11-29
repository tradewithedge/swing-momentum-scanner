"""Scanner calculations shared by the live app and offline validation."""
import numpy as np
import pandas as pd


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100)


def momentum_score(value, scale):
    if pd.isna(value):
        return np.nan
    return float(np.clip(value * scale, -100, 100))


def regime_label(score):
    if pd.isna(score):
        return "N/A"
    if score >= 50:
        return "STRONG BULL"
    if score >= 15:
        return "BULL"
    if score > -15:
        return "NEUTRAL"
    if score > -50:
        return "BEAR"
    return "STRONG BEAR"


def setup_label(row):
    """Technical setup only. Final Quality Grade is assigned after RS is calculated."""
    bull = row["Close"] > row["EMA20"] > row["EMA50"]
    bear = row["Close"] < row["EMA20"] < row["EMA50"]
    volume_ok = pd.notna(row["Volume Ratio"]) and row["Volume Ratio"] >= 1.2

    if bull and row["Momentum Score"] >= 25 and volume_ok and 50 <= row["RSI14"] <= 75:
        return "Technical Long"
    if bull and row["Momentum Score"] >= 25:
        return "Long Watch"
    if bear and row["Momentum Score"] <= -25 and volume_ok and 25 <= row["RSI14"] <= 50:
        return "Technical Short"
    if bear and row["Momentum Score"] <= -25:
        return "Short Watch"
    if abs(row["Momentum Score"]) < 15:
        return "Neutral"
    return "Mixed"


def finite_or_nan(value):
    """Convert to float only when finite; otherwise return NaN."""
    try:
        v = float(value)
        return v if np.isfinite(v) else np.nan
    except Exception:
        return np.nan


def evaluate_entry_quality(direction, ema20_distance_pct, rsi14, stop_pct=np.nan, event_block=False, event_reason="", event_unknown=False, structure_reason=""):
    """Canonical price-entry gate shared by scanner and ticker diagnostics.

    `ema20_distance_pct` is expressed in percentage points (e.g. +8.5, not 0.085).
    Scanner calls may omit stop_pct; ticker diagnostics add stop geometry and event risk.
    """
    direction = str(direction or "").upper()
    dist = finite_or_nan(ema20_distance_pct)
    rsi_value = finite_or_nan(rsi14)
    stop_value = finite_or_nan(stop_pct)

    # Gate priority: event risk precedes directional structure; data confidence
    # is handled one layer above this function.
    if event_block:
        return {
            "state": "WAIT — VERIFY EVENT" if event_unknown else "WAIT — EVENT RISK",
            "quality": "WAIT", "block": True,
            "reason": event_reason or "Earnings/event timing is not safely verified.",
        }

    if direction not in {"LONG", "SHORT"}:
        return {
            "state": "WAIT FOR STRUCTURE", "quality": "WAIT", "block": True,
            "reason": structure_reason or "Trend, momentum and relative strength are not directionally aligned.",
        }

    if not np.isfinite(dist) or not np.isfinite(rsi_value):
        return {"state": "NO TRADE", "quality": "UNKNOWN", "block": True, "reason": "Entry location could not be validated."}

    if direction == "LONG" and (dist > 8.0 or rsi_value >= 75):
        return {
            "state": "WAIT FOR PULLBACK", "quality": "WAIT", "block": True,
            "reason": f"Extended: price is {dist:+.1f}% vs EMA20 and RSI is {rsi_value:.1f}. Do not chase.",
        }
    if direction == "SHORT" and (dist < -8.0 or rsi_value <= 25):
        return {
            "state": "WAIT FOR BOUNCE", "quality": "WAIT", "block": True,
            "reason": f"Oversold: price is {dist:+.1f}% vs EMA20 and RSI is {rsi_value:.1f}. Do not chase weakness.",
        }

    if np.isfinite(stop_value):
        if stop_value > 0.10:
            return {
                "state": "WAIT FOR BETTER ENTRY", "quality": "WAIT", "block": True,
                "reason": f"Required stop is {stop_value:.1%}, above the 10% hard cap.",
            }
        if stop_value < 0.02:
            return {
                "state": "WAIT FOR STRUCTURE", "quality": "WAIT", "block": True,
                "reason": f"Required stop is only {stop_value:.1%}, too tight for a normal swing setup.",
            }

    return {"state": "ACTIONABLE", "quality": "PASS", "block": False, "reason": ""}


def sanitize_ohlcv(df):
    """Return clean OHLCV rows or an empty frame if the structure is unusable."""
    if df is None or df.empty:
        return pd.DataFrame()

    x = df.copy()
    required = ["Open", "High", "Low", "Close", "Volume"]
    missing = [c for c in required if c not in x.columns]
    if missing:
        return pd.DataFrame()

    for col in required:
        x[col] = pd.to_numeric(x[col], errors="coerce")

    x[required] = x[required].replace([np.inf, -np.inf], np.nan)

    if "Date" in x.columns:
        x["Date"] = pd.to_datetime(x["Date"], errors="coerce")
        x = x.dropna(subset=["Date"])

    # OHLC must be valid; zero/negative prices are unusable.
    x = x.dropna(subset=["Open", "High", "Low", "Close"])
    x = x[
        (x["Open"] > 0)
        & (x["High"] > 0)
        & (x["Low"] > 0)
        & (x["Close"] > 0)
    ]

    # Volume may occasionally be absent; keep the row but normalize to NaN.
    x.loc[x["Volume"] < 0, "Volume"] = np.nan

    if x.empty:
        return pd.DataFrame()

    # Remove obviously corrupt bars.
    valid_range = (x["High"] >= x[["Open", "Close", "Low"]].max(axis=1)) & (
        x["Low"] <= x[["Open", "Close", "High"]].min(axis=1)
    )
    x = x[valid_range].copy()

    return x.reset_index(drop=True)


def calculate_record(symbol, company, sector, frame, confidence):
    x = frame.copy()
    x["EMA20"] = x["Close"].ewm(span=20, adjust=False).mean()
    x["EMA50"] = x["Close"].ewm(span=50, adjust=False).mean()
    x["EMA200"] = x["Close"].ewm(span=200, adjust=False).mean()
    x["RSI14"] = rsi(x["Close"], 14)
    x["Vol20"] = x["Volume"].rolling(20).mean()
    x["Volume Ratio"] = x["Volume"] / x["Vol20"]
    x["1D %"] = x["Close"].pct_change(1)
    x["1W %"] = x["Close"].pct_change(5)
    x["1M %"] = x["Close"].pct_change(20)
    x["3M %"] = x["Close"].pct_change(60)
    x["6M %"] = x["Close"].pct_change(126)

    # Professional screening metrics.
    prev_close = x["Close"].shift(1)
    true_range = pd.concat(
        [
            x["High"] - x["Low"],
            (x["High"] - prev_close).abs(),
            (x["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    x["ATR14"] = true_range.rolling(14).mean()
    x["ATR50"] = true_range.rolling(50).mean()
    x["Dollar Volume"] = x["Close"] * x["Volume"]
    x["Avg Dollar Volume 20"] = x["Dollar Volume"].rolling(20).mean()
    x["High20"] = x["High"].rolling(20).max()
    x["High252"] = x["High"].rolling(252, min_periods=126).max()
    x["Low20"] = x["Low"].rolling(20).min()
    x["Low252"] = x["Low"].rolling(252, min_periods=126).min()
    x["Volatility20"] = x["Close"].pct_change().rolling(20).std() * np.sqrt(252)

    latest_date = pd.to_datetime(x["Date"], errors="coerce").max() if "Date" in x.columns else pd.NaT

    row = x.iloc[-1]
    record = {
        "Ticker": symbol,
        "Company": company,
        "Sector": sector,
        "Close": finite_or_nan(row["Close"]),
        "EMA20": finite_or_nan(row["EMA20"]),
        "EMA50": finite_or_nan(row["EMA50"]),
        "EMA200": finite_or_nan(row["EMA200"]),
        "RSI14": finite_or_nan(row["RSI14"]),
        "Volume Ratio": float(row["Volume Ratio"]) if pd.notna(row["Volume Ratio"]) else np.nan,
        "1D %": float(row["1D %"]) if pd.notna(row["1D %"]) else np.nan,
        "1W %": float(row["1W %"]) if pd.notna(row["1W %"]) else np.nan,
        "1M %": float(row["1M %"]) if pd.notna(row["1M %"]) else np.nan,
        "3M %": float(row["3M %"]) if pd.notna(row["3M %"]) else np.nan,
        "6M %": float(row["6M %"]) if pd.notna(row["6M %"]) else np.nan,
        "ATR14": float(row["ATR14"]) if pd.notna(row["ATR14"]) else np.nan,
        "ATR50": float(row["ATR50"]) if pd.notna(row["ATR50"]) else np.nan,
        "Avg Dollar Volume 20": float(row["Avg Dollar Volume 20"]) if pd.notna(row["Avg Dollar Volume 20"]) else np.nan,
        "High20": float(row["High20"]) if pd.notna(row["High20"]) else np.nan,
        "High252": float(row["High252"]) if pd.notna(row["High252"]) else np.nan,
        "Low20": float(row["Low20"]) if pd.notna(row["Low20"]) else np.nan,
        "Low252": float(row["Low252"]) if pd.notna(row["Low252"]) else np.nan,
        "Volatility20": float(row["Volatility20"]) if pd.notna(row["Volatility20"]) else np.nan,
        "History Days": int(len(x)),
        "Latest Date": latest_date,
        "Price Data Confidence": confidence["level"],
        "Price Data Confidence Score": confidence["score"],
        "Price Data Block": bool(confidence["block"]),
        "Price Data Note": confidence["message"],
    }
    record["Daily"] = momentum_score(record["1D %"], 2500)
    record["Weekly"] = momentum_score(record["1W %"], 700)
    record["Monthly"] = momentum_score(record["1M %"], 350)
    record["Momentum Score"] = (
        record["Daily"] * 0.40
        + record["Weekly"] * 0.35
        + record["Monthly"] * 0.25
    )
    record["Regime"] = regime_label(record["Momentum Score"])
    record["Setup"] = setup_label(record)
    return record


def calculate_regime(frames):
    score = 0.0
    rows = []

    for symbol, weight in [("SPY", 2), ("QQQ", 2), ("IWM", 1)]:
        df = frames.get(symbol)
        if df is None or df.empty:
            rows.append((symbol, "Unavailable"))
            continue

        close = df["Close"]
        ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
        ema200 = close.ewm(span=200, adjust=False).mean().iloc[-1]
        last = float(close.iloc[-1])

        if last > ema20 > ema50:
            score += weight
            signal = "Bullish trend"
        elif last < ema20 < ema50:
            score -= weight
            signal = "Bearish trend"
        else:
            signal = "Mixed trend"

        score += 0.5 if last > ema200 else -0.5
        rows.append((symbol, signal))

    vix_df = frames.get("^VIX", pd.DataFrame())
    vix = np.nan
    if not vix_df.empty:
        vix = float(vix_df["Close"].iloc[-1])
        if vix < 18:
            score += 1
            vix_signal = "Low volatility"
        elif vix > 25:
            score -= 1.5
            vix_signal = "High volatility"
        else:
            vix_signal = "Moderate volatility"
        rows.append(("VIX", f"{vix_signal} ({vix:.1f})"))

    if score >= 5:
        label, bias = "RISK-ON", "Favor long momentum"
    elif score >= 2:
        label, bias = "BULLISH", "Prefer longs"
    elif score > -2:
        label, bias = "NEUTRAL", "Demand stronger confirmation"
    elif score > -5:
        label, bias = "BEARISH", "Selective shorts / defensive"
    else:
        label, bias = "RISK-OFF", "Favor cash / quality shorts"

    return {"score": score, "label": label, "bias": bias, "vix": vix, "rows": rows}


def is_regime_aligned(row, regime):
    setup = str(row.get("Setup", ""))
    if regime["label"] in {"RISK-ON", "BULLISH"}:
        return setup in {"A+ Long", "A Long", "B+ Long", "Long Watch", "Technical Long"}
    if regime["label"] in {"RISK-OFF", "BEARISH"}:
        return setup in {"A+ Short", "A Short", "B+ Short", "Short Watch", "Technical Short"}
    return setup not in {"Neutral", "Mixed"}


def rank_records(df, spy_df, regime):
    """Professional swing-candidate ranking engine.

    Design:
    1) Tradeability gates remove low-quality / hard-to-trade names.
    2) Relative strength is measured versus SPY and within the selected universe.
    3) Quality Score (0-100) ranks trend, momentum, RS, liquidity/volume,
       volatility/risk, entry location, and market-regime fit.
    4) Setup Type describes how the stock may be tradable: breakout, pullback,
       continuation, or watch.
    """
    if df.empty:
        return df

    x = df.copy()
    numeric_cols = [
        "Close", "EMA20", "EMA50", "EMA200", "RSI14", "Volume Ratio",
        "1D %", "1W %", "1M %", "3M %", "6M %",
        "Daily", "Weekly", "Monthly", "Momentum Score",
        "ATR14", "ATR50", "Avg Dollar Volume 20", "High20", "High252",
        "Low20", "Low252", "Volatility20", "History Days",
    ]
    for col in numeric_cols:
        if col in x.columns:
            x[col] = pd.to_numeric(x[col], errors="coerce")

    # ---------------------------
    # Relative Strength vs SPY
    # ---------------------------
    if not spy_df.empty and len(spy_df) >= 127:
        spy_1m = float(spy_df["Close"].pct_change(20).iloc[-1])
        spy_3m = float(spy_df["Close"].pct_change(60).iloc[-1])
        spy_6m = float(spy_df["Close"].pct_change(126).iloc[-1])
    else:
        spy_1m = spy_3m = spy_6m = np.nan

    x["RS 1M vs SPY"] = (x["1M %"] - spy_1m) * 100.0
    x["RS 3M vs SPY"] = (x["3M %"] - spy_3m) * 100.0
    x["RS 6M vs SPY"] = (x["6M %"] - spy_6m) * 100.0

    # Dynamic weighting prevents newer stocks with missing 6M history from
    # being falsely treated as neutral. Available periods are reweighted.
    def rs_composite(row):
        values = [
            (row.get("RS 1M vs SPY"), 0.20),
            (row.get("RS 3M vs SPY"), 0.35),
            (row.get("RS 6M vs SPY"), 0.45),
        ]
        valid = [(v, w) for v, w in values if pd.notna(v)]
        if not valid:
            return np.nan
        total_w = sum(w for _, w in valid)
        return sum(v * w for v, w in valid) / total_w

    x["RS Edge"] = x.apply(rs_composite, axis=1)
    x["RS Rating"] = (
        x["RS Edge"]
        .rank(pct=True, method="average", na_option="bottom")
        .mul(99)
        .add(1)
        .round()
        .clip(1, 100)
        .astype("Int64")
    )

    # ---------------------------
    # Derived tradeability / location metrics
    # ---------------------------
    x["ATR %"] = np.where(
        x["Close"].gt(0) & x["ATR14"].notna(),
        x["ATR14"] / x["Close"] * 100.0,
        np.nan,
    )
    x["EMA20 Distance %"] = np.where(
        x["EMA20"].gt(0),
        (x["Close"] / x["EMA20"] - 1.0) * 100.0,
        np.nan,
    )
    x["20D High Distance %"] = np.where(
        x["High20"].gt(0),
        (x["Close"] / x["High20"] - 1.0) * 100.0,
        np.nan,
    )
    x["52W High Distance %"] = np.where(
        x["High252"].gt(0),
        (x["Close"] / x["High252"] - 1.0) * 100.0,
        np.nan,
    )

    # ---------------------------
    # Hard tradeability gates
    # ---------------------------
    price_ok = x["Close"].fillna(0) >= 10.0
    liquidity_ok = x["Avg Dollar Volume 20"].fillna(0) >= 20_000_000
    history_ok = x["History Days"].fillna(0) >= 126
    atr_ok = x["ATR %"].between(1.0, 8.0, inclusive="both")
    data_ok = x[["Close", "EMA20", "EMA50", "RSI14", "Momentum Score"]].notna().all(axis=1)
    if "Price Data Block" in x.columns:
        price_confidence_ok = ~x["Price Data Block"].fillna(True).astype(bool)
    else:
        price_confidence_ok = pd.Series(True, index=x.index)

    x["Tradeable"] = price_ok & liquidity_ok & history_ok & atr_ok & data_ok & price_confidence_ok

    def gate_reason(row):
        reasons = []
        if pd.isna(row.get("Close")) or row["Close"] < 10:
            reasons.append("price < $10")
        if pd.isna(row.get("Avg Dollar Volume 20")) or row["Avg Dollar Volume 20"] < 20_000_000:
            reasons.append("20D dollar volume < $20M")
        if pd.isna(row.get("History Days")) or row["History Days"] < 126:
            reasons.append("insufficient price history")
        if pd.isna(row.get("ATR %")):
            reasons.append("ATR unavailable")
        elif not (1.0 <= row["ATR %"] <= 8.0):
            reasons.append("ATR% outside 1-8%")
        if bool(row.get("Price Data Block", False)):
            reasons.append("LOW price-data confidence")
        return "; ".join(reasons)

    x["Gate Note"] = x.apply(gate_reason, axis=1)

    # ---------------------------
    # Direction / market regime
    # ---------------------------
    long_direction = x["Momentum Score"] >= 15
    short_direction = x["Momentum Score"] <= -15

    long_trend = (
        (x["Close"] > x["EMA20"])
        & (x["EMA20"] > x["EMA50"])
        & (x["EMA50"] > x["EMA200"])
        & (x["Close"] > x["EMA200"])
    )
    short_trend = (
        (x["Close"] < x["EMA20"])
        & (x["EMA20"] < x["EMA50"])
        & (x["EMA50"] < x["EMA200"])
        & (x["Close"] < x["EMA200"])
    )

    long_rs = (x["RS Rating"] >= 70) & (x["RS Edge"] > 0)
    short_rs = (x["RS Rating"] <= 31) & (x["RS Edge"] < 0)

    # Strict directional alignment used by scanner grading/actionability.
    aligned_long = long_trend & (x["Momentum Score"] >= 15) & (x["RS Edge"] > 0)
    aligned_short = short_trend & (x["Momentum Score"] <= -15) & (x["RS Edge"] < 0)

    long_location = (
        x["EMA20 Distance %"].between(-2.5, 8.0, inclusive="both")
        & (x["RSI14"] < 75)
    )
    short_location = (
        x["EMA20 Distance %"].between(-8.0, 2.5, inclusive="both")
        & (x["RSI14"] > 25)
    )

    # Volume confirmation: allow ordinary volume for pullbacks, stronger volume
    # is rewarded separately rather than required for every good setup.
    volume_healthy = x["Volume Ratio"].fillna(0) >= 0.75
    volume_strong = x["Volume Ratio"].fillna(0) >= 1.20

    # Momentum persistence across 1M/3M/6M.
    long_persistence = (
        (x["1M %"].fillna(-999) > 0)
        & (x["3M %"].fillna(-999) > 0)
        & (x["6M %"].fillna(-999) > 0)
    )
    short_persistence = (
        (x["1M %"].fillna(999) < 0)
        & (x["3M %"].fillna(999) < 0)
        & (x["6M %"].fillna(999) < 0)
    )

    if regime["label"] in {"RISK-ON", "BULLISH"}:
        long_regime = pd.Series(True, index=x.index)
        short_regime = pd.Series(False, index=x.index)
    elif regime["label"] in {"RISK-OFF", "BEARISH"}:
        long_regime = pd.Series(False, index=x.index)
        short_regime = pd.Series(True, index=x.index)
    else:
        long_regime = pd.Series(True, index=x.index)
        short_regime = pd.Series(True, index=x.index)

    # ---------------------------
    # 100-point Professional Quality Score
    # ---------------------------
    # Trend 25, RS 20, momentum 15, liquidity 10, volume 10,
    # entry location 10, risk/ATR 5, regime fit 5.
    long_score = (
        np.where(long_trend, 25, np.where((x["Close"] > x["EMA50"]) & (x["Close"] > x["EMA200"]), 15, 0))
        + np.where(long_rs, 20, np.where((x["RS Rating"] >= 55) & (x["RS Edge"] > 0), 10, 0))
        + np.where((x["Momentum Score"] >= 40) & long_persistence, 15,
                   np.where(x["Momentum Score"] >= 25, 10, np.where(x["Momentum Score"] >= 15, 5, 0)))
        + np.where(liquidity_ok, 10, 0)
        + np.where(volume_strong, 10, np.where(volume_healthy, 6, 0))
        + np.where(long_location, 10, 0)
        + np.where(atr_ok, 5, 0)
        + np.where(long_regime, 5, 0)
    )

    short_score = (
        np.where(short_trend, 25, np.where((x["Close"] < x["EMA50"]) & (x["Close"] < x["EMA200"]), 15, 0))
        + np.where(short_rs, 20, np.where((x["RS Rating"] <= 45) & (x["RS Edge"] < 0), 10, 0))
        + np.where((x["Momentum Score"] <= -40) & short_persistence, 15,
                   np.where(x["Momentum Score"] <= -25, 10, np.where(x["Momentum Score"] <= -15, 5, 0)))
        + np.where(liquidity_ok, 10, 0)
        + np.where(volume_strong, 10, np.where(volume_healthy, 6, 0))
        + np.where(short_location, 10, 0)
        + np.where(atr_ok, 5, 0)
        + np.where(short_regime, 5, 0)
    )

    # Candidate quality is direction-aware. Trend structure determines which
    # side's score is relevant; mixed structure is capped below watchlist grade.
    mixed_score = np.minimum(np.maximum(long_score, short_score), 64)
    x["Quality Score"] = np.where(
        long_trend,
        long_score,
        np.where(short_trend, short_score, mixed_score),
    ).astype(float)

    # Hard-gate failures cannot be quality candidates.
    x.loc[~x["Tradeable"], "Quality Score"] = np.minimum(
        x.loc[~x["Tradeable"], "Quality Score"], 49
    )

    # ---------------------------
    # Setup classification
    # ---------------------------
    near_20d_high = x["20D High Distance %"].between(-3.0, 0.5, inclusive="both")
    near_52w_high = x["52W High Distance %"].between(-8.0, 0.5, inclusive="both")
    long_pullback = (
        long_trend
        & x["EMA20 Distance %"].between(-2.0, 3.0, inclusive="both")
        & x["RSI14"].between(45, 65, inclusive="both")
    )
    short_pullback = (
        short_trend
        & x["EMA20 Distance %"].between(-3.0, 2.0, inclusive="both")
        & x["RSI14"].between(35, 55, inclusive="both")
    )
    long_breakout = long_trend & near_20d_high & near_52w_high & volume_strong & long_rs
    short_breakdown = short_trend & (x["Close"] <= x["Low20"] * 1.03) & volume_strong & short_rs

    x["Setup Type"] = "Watch"
    x.loc[aligned_long, "Setup Type"] = "Trend Continuation"
    x.loc[aligned_short, "Setup Type"] = "Trend Continuation Short"
    x.loc[long_pullback, "Setup Type"] = "Pullback to Trend"
    x.loc[short_pullback, "Setup Type"] = "Rally into Resistance"
    x.loc[long_breakout, "Setup Type"] = "Breakout"
    x.loc[short_breakdown, "Setup Type"] = "Breakdown"

    # ---------------------------
    # Professional grade
    # ---------------------------
    x["Setup"] = "Avoid"
    x.loc[x["Tradeable"] & aligned_long & (x["Quality Score"] >= 90), "Setup"] = "A+ Long"
    x.loc[x["Tradeable"] & aligned_long & x["Quality Score"].between(82, 89.999), "Setup"] = "A Long"
    x.loc[x["Tradeable"] & aligned_long & x["Quality Score"].between(74, 81.999), "Setup"] = "B+ Long"
    x.loc[x["Tradeable"] & aligned_long & x["Quality Score"].between(65, 73.999), "Setup"] = "Long Watch"

    x.loc[x["Tradeable"] & aligned_short & (x["Quality Score"] >= 90), "Setup"] = "A+ Short"
    x.loc[x["Tradeable"] & aligned_short & x["Quality Score"].between(82, 89.999), "Setup"] = "A Short"
    x.loc[x["Tradeable"] & aligned_short & x["Quality Score"].between(74, 81.999), "Setup"] = "B+ Short"
    x.loc[x["Tradeable"] & aligned_short & x["Quality Score"].between(65, 73.999), "Setup"] = "Short Watch"

    x.loc[x["Momentum Score"].abs() < 15, "Setup"] = "Neutral"

    # Canonical price-entry gate. Scanner does not fetch earnings metadata for every
    # symbol; final event verification remains part of the ticker diagnostic.
    entry_results = []
    for idx, row in x.iterrows():
        if bool(aligned_long.loc[idx]):
            direction = "LONG"
            structure_reason = ""
        elif bool(aligned_short.loc[idx]):
            direction = "SHORT"
            structure_reason = ""
        else:
            direction = ""
            if bool(long_trend.loc[idx]):
                if row.get("Momentum Score", 0) < 15:
                    structure_reason = "Bullish trend lacks sufficient positive momentum (need ≥ +15)."
                else:
                    structure_reason = "Bullish trend lacks positive RS Edge versus SPY."
            elif bool(short_trend.loc[idx]):
                if row.get("Momentum Score", 0) > -15:
                    structure_reason = "Bearish trend lacks sufficient negative momentum (need ≤ -15)."
                else:
                    structure_reason = "Bearish trend lacks negative RS Edge versus SPY."
            else:
                structure_reason = "EMA trend structure is mixed; wait for directional structure."
        entry_results.append(
            evaluate_entry_quality(
                direction,
                row.get("EMA20 Distance %", np.nan),
                row.get("RSI14", np.nan),
                structure_reason=structure_reason,
            )
        )
    x["Price Entry State"] = [r["state"] for r in entry_results]
    price_data_block = x.get("Price Data Block", pd.Series(False, index=x.index)).fillna(True).astype(bool)
    raw_entry_pass = pd.Series([not r["block"] for r in entry_results], index=x.index)
    x["Price Entry Gate Pass"] = raw_entry_pass & ~price_data_block

    # Scanner candidate gate: only graded A+/A/B+ setups can advance to the
    # final VERIFY EVENT + STOP stage. Lower-quality/watch setups stay WAIT.
    scanner_candidate_ok = x["Setup"].astype(str).str.startswith(("A+ ", "A ", "B+ "))
    x["Candidate Quality Gate Pass"] = scanner_candidate_ok & x["Tradeable"].fillna(False).astype(bool)
    x["Entry Quality"] = np.where(
        price_data_block,
        "N/A — DATA ISSUE",
        np.where(raw_entry_pass, "PRICE READY", [r["quality"] for r in entry_results]),
    )
    x["Entry Block Reason"] = [r["reason"] for r in entry_results]
    x.loc[price_data_block, "Entry Block Reason"] = x.loc[price_data_block, "Price Data Note"].fillna(
        "LOW price-data confidence"
    ) if "Price Data Note" in x.columns else "LOW price-data confidence"
    x["Scanner Action"] = np.where(
        price_data_block,
        "DATA BLOCK",
        np.where(
            ~x["Candidate Quality Gate Pass"],
            "WAIT FOR QUALITY",
            np.where(x["Price Entry Gate Pass"], "VERIFY EVENT + STOP", x["Price Entry State"]),
        ),
    )

    # Phase 2E.3 decision-first scanner fields.
    # Presentation only: these fields summarize existing frozen candidate/entry/action
    # gates and do not alter scoring, thresholds, ranking, provider roles or actionability.
    def scanner_candidate_quality_label(setup_value):
        setup_text = str(setup_value or "")
        if setup_text.startswith("A+ "):
            return "A+"
        if setup_text.startswith("A "):
            return "A"
        if setup_text.startswith("B+ "):
            return "B+"
        if setup_text in {"Long Watch", "Short Watch"}:
            return "WATCH"
        if setup_text == "Neutral":
            return "NEUTRAL"
        return "AVOID"

    x["Candidate Quality"] = x["Setup"].map(scanner_candidate_quality_label)
    x["Entry Status"] = np.where(
        price_data_block,
        "N/A — DATA ISSUE",
        np.where(raw_entry_pass, "PRICE READY", x["Price Entry State"]),
    )
    x["Action"] = x["Scanner Action"]

    def scanner_main_reason(row):
        action = str(row.get("Scanner Action", "") or "")
        if action == "DATA BLOCK":
            return "Price data confidence block"
        if action == "WAIT FOR QUALITY":
            gate_note = str(row.get("Gate Note", "") or "").strip()
            if not bool(row.get("Tradeable", False)) and gate_note:
                return "Tradeability gate — " + gate_note
            return "Candidate quality below B+ gate"
        if action == "VERIFY EVENT + STOP":
            return "Price ready — verify event + stop"
        if action == "WAIT FOR PULLBACK":
            return "Extended / chase risk"
        if action == "WAIT FOR BOUNCE":
            return "Oversold / chase risk"
        if action == "WAIT FOR BETTER ENTRY":
            return "Stop / entry geometry not ready"
        if action == "WAIT FOR STRUCTURE":
            return "Directional structure not ready"
        if action == "NO TRADE":
            return "No validated entry"
        detail = str(row.get("Entry Block Reason", "") or "").strip()
        return detail or action or "Review setup"

    x["Main Reason"] = x.apply(scanner_main_reason, axis=1)

    # Explainability columns.
    x["Trend Check"] = np.where(long_trend | short_trend, "✅", "❌")
    x["Momentum Check"] = np.where(
        ((aligned_long & (x["Momentum Score"] >= 25)) | (aligned_short & (x["Momentum Score"] <= -25))),
        "✅", "❌"
    )
    x["RS Check"] = np.where((aligned_long & long_rs) | (aligned_short & short_rs), "✅", "❌")
    x["Volume Check"] = np.where(volume_healthy, "✅", "❌")
    x["Extension Check"] = np.where(long_location | short_location, "✅", "❌")
    x["Liquidity Check"] = np.where(liquidity_ok, "✅", "❌")
    x["Regime Check"] = np.where(
        (long_direction & long_regime) | (short_direction & short_regime), "✅", "❌"
    )

    def quality_note(row):
        if not bool(row.get("Tradeable", False)):
            return "Fails tradeability gate: " + (row.get("Gate Note") or "data/liquidity requirement")
        if abs(row.get("Momentum Score", 0)) < 15:
            return "Neutral momentum; no directional edge."
        strengths = []
        weaknesses = []
        checks = [
            ("trend", row.get("Trend Check")),
            ("relative strength", row.get("RS Check")),
            ("volume", row.get("Volume Check")),
            ("entry location", row.get("Extension Check")),
            ("liquidity", row.get("Liquidity Check")),
            ("regime", row.get("Regime Check")),
        ]
        for name, check in checks:
            (strengths if check == "✅" else weaknesses).append(name)
        note = f"{int(row['Quality Score'])}/100 quality score."
        if not bool(row.get("Price Entry Gate Pass", False)) and row.get("Entry Block Reason"):
            note += " Candidate quality is separate from entry quality: WAIT — " + str(row.get("Entry Block Reason"))
        if strengths:
            note += " Strengths: " + ", ".join(strengths) + "."
        if weaknesses:
            note += " Improve/monitor: " + ", ".join(weaknesses) + "."
        return note

    x["Setup Note"] = x.apply(quality_note, axis=1)

    # Regime alignment.
    x["Regime Aligned"] = x.apply(is_regime_aligned, axis=1, args=(regime,))


    # Ranking is now dominated by the professional Quality Score.
    # RS and volume are tie-breakers only.
    directional_rs_tiebreak = np.where(
        long_trend,
        x["RS Edge"].fillna(0).clip(-10, 10),
        np.where(short_trend, -x["RS Edge"].fillna(0).clip(-10, 10), 0),
    )
    x["Adjusted Score"] = (
        x["Quality Score"]
        + directional_rs_tiebreak * 0.20
        + (x["Volume Ratio"].fillna(1) - 1).clip(-0.5, 1.5) * 2.0
    )
    x["Adjusted Score"] = x["Adjusted Score"].replace([np.inf, -np.inf], np.nan).fillna(-9999.0)
    ranks = x["Adjusted Score"].rank(method="min", ascending=False, na_option="bottom")
    x["Rank"] = ranks.fillna(len(x) + 1).round().astype("Int64")
    return x


def classify_confidence(valid, reason, fresh, fresh_reason, missing, calendar_source):
    if not valid:
        return {
            "level": "LOW",
            "score": 0,
            "block": True,
            "message": f"Invalid/insufficient price data: {reason}",
            "missing": [],
        }


    if not fresh:
        return {
            "level": "LOW",
            "score": 20,
            "block": True,
            "message": fresh_reason,
            "missing": missing,
        }

    if len(missing) == 0:
        return {
            "level": "HIGH",
            "score": 100,
            "block": False,
            "message": f"Latest completed XNYS session is current and no recent exchange-session gaps were detected ({calendar_source}).",
            "missing": [],
        }

    if len(missing) == 1:
        d = pd.Timestamp(missing[0]).strftime("%d-%b-%Y")
        return {
            "level": "MEDIUM",
            "score": 70,
            "block": False,
            "message": (
                f"Latest completed session is current, but one isolated recent data gap was detected: {d}. "
                "Signals remain usable with reduced confidence."
            ),
            "missing": missing,
        }

    formatted = ", ".join(pd.Timestamp(d).strftime("%d-%b-%Y") for d in missing[:5])
    return {
        "level": "LOW",
        "score": 35,
        "block": True,
        "message": (
            f"Multiple recent data gaps were detected ({len(missing)}): {formatted}. "
            "Actionable signals are blocked until data quality improves."
        ),
        "missing": missing,
    }


EARNINGS_HARD_BLOCK_DAYS = 3
EARNINGS_CAUTION_DAYS = 14
RECENT_EARNINGS_GRACE_DAYS = 5


def classify_earnings_event(metadata, today):
    """Convert earnings metadata into a conservative event-risk state.

    Phase 1.3 separates *date availability* from *date certainty*:
      CONFIRMED = explicitly verified by a primary/company source or override.
      ESTIMATED       = provider-supplied future date (Yahoo routes in this build).
      ESTIMATE_WINDOW = adjacent independent estimates disagree by one day; exact timing unconfirmed.
      UNKNOWN         = no usable next event date.

    Estimated dates still protect the account: if an estimate falls inside the
    hard danger window, the engine blocks new swing entries conservatively.
    """
    market_day = pd.Timestamp(today).normalize()
    next_date = metadata.get("next_earnings_date")
    last_date = metadata.get("last_earnings_date")
    legacy_date = metadata.get("earnings_date")
    source = metadata.get("earnings_source", "") or "Unverified"
    certainty = str(metadata.get("earnings_certainty", "UNKNOWN") or "UNKNOWN").upper()
    if certainty not in {"CONFIRMED", "CORROBORATED", "ESTIMATED", "ESTIMATE_WINDOW", "CONFLICT", "UNKNOWN"}:
        certainty = "UNKNOWN"
    conflict_detail = str(metadata.get("event_conflict", "") or "")

    def _fmt(ts):
        return pd.Timestamp(ts).normalize().strftime("%d-%b-%Y")

    def _confidence_for(cert):
        if cert == "CONFIRMED":
            return "HIGH — CONFIRMED"
        if cert == "CORROBORATED":
            return "MEDIUM-HIGH — CORROBORATED"
        if cert == "ESTIMATED":
            return "MEDIUM — ESTIMATED"
        if cert == "ESTIMATE_WINDOW":
            return "MEDIUM — ESTIMATE WINDOW"
        if cert == "CONFLICT":
            return "LOW — SOURCE CONFLICT"
        return "LOW — UNKNOWN"


    if certainty == "ESTIMATE_WINDOW":
        start = metadata.get("event_window_start")
        end = metadata.get("event_window_end")
        if start is None or pd.isna(start):
            start = next_date
        if end is None or pd.isna(end):
            end = next_date
        start = pd.Timestamp(start).normalize() if start is not None and not pd.isna(start) else pd.NaT
        end = pd.Timestamp(end).normalize() if end is not None and not pd.isna(end) else pd.NaT
        if pd.notna(start) and pd.notna(end):
            earliest_days = (start - market_day).days
            latest_days = (end - market_day).days
            day_text = (
                f"{earliest_days}–{latest_days} days away" if earliest_days != latest_days
                else ("Today" if earliest_days == 0 else f"{earliest_days} days away")
            )
            window_text = f"{_fmt(start)} to {_fmt(end)} — {day_text}"
            note = str(metadata.get("event_window_note", "") or "")
            return {
                "text": window_text, "risk": True, "state": "WINDOW", "block": True,
                "block_reason": (note + " " if note else "")
                    + "New swing entries are blocked until the exact event timing is sufficiently verified.",
                "event_date": start, "source": source,
                "confidence": "MEDIUM — ESTIMATE WINDOW", "certainty": "ESTIMATE_WINDOW",
            }

    if certainty == "CONFLICT":
        return {
            "text": conflict_detail or "Earnings sources disagree on the next report date",
            "risk": True, "state": "UNKNOWN", "block": True,
            "block_reason": (conflict_detail or "Earnings-date sources conflict.")
                + " New swing entries are blocked until the event date is re-verified.",
            "event_date": pd.Timestamp(next_date).normalize() if next_date is not None and not pd.isna(next_date) else pd.NaT,
            "source": source, "confidence": "LOW — SOURCE CONFLICT", "certainty": "CONFLICT",
        }

    if next_date is not None and not pd.isna(next_date):
        event_date = pd.Timestamp(next_date).normalize()
        days = (event_date - market_day).days
        confidence = _confidence_for(certainty)
        if days < 0:
            return {
                "text": f"{_fmt(event_date)} — provider date has passed; next date needs re-verification",
                "risk": False, "state": "UNKNOWN", "block": True,
                "block_reason": "The stored earnings date has passed and the next earnings date is not verified.",
                "event_date": event_date, "source": source, "confidence": "LOW — UNKNOWN",
                "certainty": "UNKNOWN",
            }

        text = f"{_fmt(event_date)} — Today" if days == 0 else f"{_fmt(event_date)} — {days} days away"
        label = (
            "Confirmed earnings" if certainty == "CONFIRMED" else
            "Corroborated earnings estimate" if certainty == "CORROBORATED" else
            "Estimated earnings date"
        )

        if days <= EARNINGS_HARD_BLOCK_DAYS:
            return {
                "text": text, "risk": True, "state": "HIGH", "block": True,
                "block_reason": (
                    f"{label} is {text}. New swing entries are blocked inside the "
                    f"{EARNINGS_HARD_BLOCK_DAYS}-day earnings danger window."
                ),
                "event_date": event_date, "source": source, "confidence": confidence,
                "certainty": certainty,
            }
        if days <= EARNINGS_CAUTION_DAYS:
            return {
                "text": text, "risk": True, "state": "CAUTION", "block": False,
                "block_reason": "", "event_date": event_date, "source": source,
                "confidence": confidence, "certainty": certainty,
            }
        return {
            "text": text, "risk": False, "state": "CLEAR", "block": False,
            "block_reason": "", "event_date": event_date, "source": source,
            "confidence": confidence, "certainty": certainty,
        }

    if last_date is not None and not pd.isna(last_date):
        event_date = pd.Timestamp(last_date).normalize()
        days_since = (market_day - event_date).days
        if 0 <= days_since <= RECENT_EARNINGS_GRACE_DAYS:
            text = (
                f"{_fmt(event_date)} — reported today" if days_since == 0 else
                f"{_fmt(event_date)} — reported {days_since} day{'s' if days_since != 1 else ''} ago"
            )
            return {
                "text": text, "risk": False, "state": "RECENT", "block": False,
                "block_reason": "", "event_date": event_date, "source": source,
                "confidence": "MEDIUM — NEXT DATE UNKNOWN", "certainty": "UNKNOWN",
            }
        return {
            "text": f"Last verified report: {_fmt(event_date)} — next earnings date not verified",
            "risk": False, "state": "UNKNOWN", "block": True,
            "block_reason": "The next earnings date could not be verified. Unknown event risk is not treated as safe.",
            "event_date": event_date, "source": source, "confidence": "LOW — UNKNOWN",
            "certainty": "UNKNOWN",
        }

    # Compatibility path for metadata created by an older cached app version.
    if legacy_date is not None and not pd.isna(legacy_date):
        event_date = pd.Timestamp(legacy_date).normalize()
        delta = (event_date - market_day).days
        if delta >= 0:
            temp = dict(metadata)
            temp["next_earnings_date"] = event_date
            temp["last_earnings_date"] = None
            temp.setdefault("earnings_certainty", "ESTIMATED")
            return classify_earnings_event(temp, today=market_day)
        if -delta <= RECENT_EARNINGS_GRACE_DAYS:
            temp = dict(metadata)
            temp["next_earnings_date"] = None
            temp["last_earnings_date"] = event_date
            return classify_earnings_event(temp, today=market_day)

    return {
        "text": "Unknown — earnings date not verified",
        "risk": False, "state": "UNKNOWN", "block": True,
        "block_reason": "Earnings timing could not be verified. Unknown event risk is not treated as safe.",
        "event_date": pd.NaT, "source": source, "confidence": "LOW — UNKNOWN",
        "certainty": "UNKNOWN",
    }
