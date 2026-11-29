# Regime-Aware Swing Momentum Scanner — Roadmap

**Status date:** 2026-11-30
**App build in this revision:** `v7.12.0-P2F3-LIFECYCLE-HARDENING`

## Roadmap principle

> **Find Edge → Execute Edge → Prove Edge → Improve Edge**

# Phase 2E.3 — Final Market Scanner Decision UX

**Status:** Implemented. Formal acceptance evidence is pending.

## Objective

Turn the large-universe scanner from an indicator-heavy table into a decision-first surface.

Required primary hierarchy:

> **Ticker → Candidate Quality → Entry Status → Action → Main Reason**

## Critical scope rule

Scanner-level “entry readiness” is intentionally not the same as fully verified ticker actionability.

A scanner row that passes price-entry geometry may still require:

> **VERIFY EVENT + STOP**

Therefore Phase 2E.3 must distinguish:

- **Candidate Quality** — stock/setup quality
- **Entry Status** — price readiness / wait condition
- **Action** — scanner action, including VERIFY EVENT + STOP
- **Main Reason** — dominant reason for WAIT / verification / readiness

Do not relabel `VERIFY EVENT + STOP` as fully ACTIONABLE.

## Main Reason examples

- Data issue
- Candidate quality below gate
- Trend / directional structure
- Extended / chase risk
- Momentum not ready
- Stop / location concern
- Regime misalignment
- Price ready — verify event + stop
- Setup developing

## UX rule

The first visible scanner columns should support a decision without requiring interpretation of RS Rating, Momentum Score, RSI, Volume Ratio, ATR or EMA20 distance. Those remain evidence columns later in the table/details.

## Freeze condition

After Phase 2E.3 is accepted:

> **Freeze UX except defects.**

No scoring weights, thresholds, provider roles or frozen gates change during 2E.3.

# Phase 2F — Candidate Lifecycle / State Tracking

- P2F.1 Candidate Lifecycle Foundation and P2F.2 Trigger State Foundation are implemented.
- P2F.3 adds completed-session and price-data holds, per-candidate retry guards, conditional persistence, rediscovery and history checks, and protection for reserved ACTIVE state. **Completed and accepted on 2026-11-30 MYT** at [`9a40979`](https://github.com/tradewithedge/swing-momentum-scanner/commit/9a409793a5a31f59ac08ee95393108e6749bb1ed).
- Tracked candidate states are WATCH, DEVELOPING, READY, TRIGGER, and INVALIDATED. DISCOVERED and REDISCOVERED are history events. ACTIVE requires future verified position evidence. UNTRACKED is a display classification.
- TRIGGER requires a later completed session to close strictly beyond the stored READY 20-day reference with volume ratio at least 1.50x. It still requires **VERIFY EVENT + STOP**.

# P1 — Alpaca Data Reliability Benchmark

Current roles remain frozen during benchmark:

- Yahoo/yfinance = PRIMARY
- Stooq = RECOVERY
- GitHub = LAST-GOOD SCANNER SNAPSHOT RECOVERY
- Alpaca = SHADOW / VALIDATION

# Phase 2G — Historical Validation / Backtesting

P2G.1 Validation Data Foundation is the current milestone. Audit, architecture, and proposal are authorized. Implementation awaits explicit approval. The phase will establish reproducible completed-session snapshots, point-in-time data provenance where available, and no-lookahead checks.

P2G.2 Historical Outcome Engine remains planned and follows the accepted P2G.1 foundation. Validate Candidate grade, Entry grade, regime, RS, stress resilience, contextual volume, extension, ATR, setup type, stop geometry, event proximity and data-confidence states.

# Forward Test Lab

> **Signal Quality ≠ Execution Capture**

Track Signal Capture Rate, Missed Opportunity R, slippage and trigger latency.

# Phase 2H — Calibration

Only after evidence.

# Phase 2I — Portfolio / Risk Integration

Preferred broker layer:

> **IBKR**

# Phase 2J — Workflow Automation

Target:

> Market Regime → Scan → Rank → Lifecycle → READY/TRIGGER → Event Verification → Position Sizing → Portfolio Risk → Execution Plan

# v3.0 — Production Freeze

Requires validated data/scoring, calibrated thresholds, lifecycle, forward-test evidence, regression-test coverage, portfolio-risk integration, stable UX and reproducible deployment.
