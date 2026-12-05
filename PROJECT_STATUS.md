# Regime-Aware Swing Momentum Scanner — Project Status

**Status date:** 2026-11-30
**Repository:** `tradewithedge/swing-momentum-scanner`
**App build in this revision:** `v7.13.0-P2G1-VALIDATION-FOUNDATION`
**Scoring/data compatibility key:** `v7.4.5-P2C-FREEZE`

## Executive status

The project has largely completed the **reliable scanner** stage and is advanced in the **decision-engine** stage. It is **not yet a statistically validated trading system**.

> Reliable Data → Reliable Signals → Candidate Lifecycle → Execution Capture → Historical Validation → Forward Validation → Calibration → Portfolio Integration → Production

## Frozen philosophy

- **QUALITY COMES FIRST**
- **TRADE WITH EDGE**
- **NO CHASE**
- **NO TRADE is a valid decision**
- **Candidate Quality ≠ Entry Quality ≠ Action**
- An A/A+ stock is not automatically an A/A+ actionable entry
- Entry quality is a hard gate
- Low-confidence or ambiguous data must fail closed

## Current functional status

| Area | Status | Notes |
|---|---|---|
| Core scanner | Mature | Large-universe scanner working |
| Market regime | Implemented | Regime-first architecture |
| Candidate Quality | Implemented | Decision-layer separation implemented; feature-level separation remains a P1 research item |
| Entry Quality | Implemented | Full ticker-level decision engine; scanner-level entry readiness is intentionally partial |
| Actionability | Implemented | Full ticker-level LONG / WAIT / blocked logic |
| Scanner actionability | Partial by design | Price-ready scanner rows require **VERIFY EVENT + STOP** before full actionability |
| Trade Plan | Implemented | Entry, stop, targets, R multiples |
| Completed-session protection | Strong | XNYS calendar normally used; documented fallback exists if calendar resolution is unavailable |
| Price Data Confidence | Strong | User-visible decision is fail-closed |
| Diagnostic encapsulation | Implemented | `compute_search_diagnostic()` applies the price-confidence block before returning |
| Fundamental/Event Confidence | Good | UNKNOWN distinct from safe |
| Provider health | Implemented | CORE / RECOVERY / UNIVERSE / ANCILLARY |
| Circuit breakers | Implemented | Route-scoped containment |
| Durable recovery | Implemented | GitHub last-good **scanner snapshot** recovery |
| Responsive UX | Completed | Phase 2E.1 |
| Decision-first ticker UX | Completed | Phase 2E.2 |
| Final scanner UX | Implemented | P2E.3 formal acceptance evidence is still open |
| Candidate lifecycle | **P2F.3 completed and accepted** | P2F.1 and P2F.2 foundations retained. Accepted on 2026-11-30 MYT |
| Alpaca shadow benchmark | Planned | External connection tested |
| IBKR portfolio/execution layer | Planned | External connection tested |
| Historical validation | P2G.1 foundation accepted | P2G.2 engineering through Gate 4 authorized; historical qualification awaits separate approval |
| Automated lifecycle regression suite | Available | Run `python -m unittest discover -s tests -v` from the repository root |
| Calibration | Planned | Phase 2H |
| Portfolio risk | Planned | Phase 2I |
| Workflow automation | Planned | Phase 2J |
| Production freeze | Future | v3.0 |

## Frozen rules at current checkpoint

- `MIN_ACTIONABLE_CANDIDATE_GRADES = {"A+", "A", "B+"}`
- Extended if >8% above EMA20 **or** RSI >= 75
- Oversold if >8% below EMA20 **or** RSI <= 25
- Earnings hard block: 3 days
- Earnings caution: 14 days
- Stop hard cap: 10%
- Completed-session signals are the operating rule
- XNYS calendar is the normal session source
- 120-minute post-close publication buffer
- Scan reuse up to 15 minutes
- Stale/in-progress/ambiguous price data fails closed

### Session-control implementation seam

The normal implementation uses `exchange_calendars` / XNYS. If the calendar library is unavailable or errors, current code contains a weekday / approximately 18:00 ET fallback. This is a **resilience fallback**, not the preferred signal-source rule.

Before v3.0, explicitly decide whether production should validate/retain this fallback or fail closed when XNYS calendar resolution is unavailable.

## Reliability architecture

### Individual ticker fresh OHLCV recovery

1. Yahoo/yfinance primary
2. Yahoo `Ticker.history` recovery
3. Stooq individual-ticker fallback / repair
4. Fail closed if reliable fresh ticker history cannot be obtained

### System-level scanner recovery

GitHub durable storage is **not an arbitrary individual-ticker OHLCV fallback**.

Its role is:

> **LAST-GOOD SCANNER SNAPSHOT RECOVERY**

It preserves/restores durable scanner-universe state when a fresh scan is unusable or the Streamlit container is replaced.

Failed/empty fresh scans must never overwrite good durable scanner state.

## Candidate / Entry / Action scope clarification

### Ticker decision engine

The ticker workflow performs the fullest current decision sequence:

> Event → Candidate Quality → Directional Structure → Location → Stop/R:R → Data Confidence override

### Scanner

The universe scanner intentionally avoids expensive full event/stop verification for every ticker.

A scanner row that is price-ready may therefore show:

> **VERIFY EVENT + STOP**

This means:

> **price-ready candidate, not yet fully ACTIONABLE**

P2E.3 surfaces this distinction in the decision-first scanner.

## Price-data confidence enforcement

`compute_search_diagnostic()` applies the gate before returning. A low-confidence result returns WAIT and clears actionable prices and reward-to-risk fields. The lifecycle consumes the scanner's price-confidence block and separately verifies the completed XNYS session and provider health.

## Candidate vs Entry feature-separation seam

The decision/UI architecture already distinguishes Candidate Quality from Entry Quality.

However, the frozen Candidate scoring still contains some tactical features such as entry location, volume, short-term momentum/acceleration, ATR/risk and regime fit.

Therefore:

> **Decision-layer separation = implemented**  
> **Feature-level separation = not yet complete**

Feature migration/reweighting remains a **P1 research hypothesis** and must not be changed before Phase 2G evidence.

## Cold-start continuity audit — PASS

On 2026-09-04, a fresh ChatGPT session with no prior project context reconstructed the project using only the GitHub repository documentation and code.

It correctly identified the frozen baseline, compatibility key, Candidate/Entry/Action architecture, current provider roles, Alpaca and IBKR roles, exact NEXT phase, roadmap through v3.0, and the distinction between a frozen baseline and validated edge.

**Continuity status: PASS / FREEZE.**

## Accepted P2F.3 baseline

[Accepted commit `9a409793a5a31f59ac08ee95393108e6749bb1ed`](https://github.com/tradewithedge/swing-momentum-scanner/commit/9a409793a5a31f59ac08ee95393108e6749bb1ed). Verification on that exact revision passed all 24 lifecycle tests, the Streamlit scanner-entry smoke test, legacy schema-v1 restoration, Python compilation, and the whitespace checks. The tested files matched the GitHub revision.

## Immediate sequence

1. P2G.1 — Validation Data Foundation. Accepted and closed.
2. P2G.2 — Historical Outcome Engine. Synthetic engineering through Gate 4; Gates 5–6 remain unauthorized.
3. Forward Test Lab.
4. P2H — Calibration.
5. P2I — Portfolio / Risk Integration.
6. P2J — Workflow Automation.
7. v3.0 — Production freeze.

The Alpaca data reliability benchmark remains planned under the shadow-provider policy.

## Development rule

Do not change weights, thresholds or gates because of one ticker.

> Observation → Hypothesis → Historical Test → Forward Test → Evidence → Calibration
