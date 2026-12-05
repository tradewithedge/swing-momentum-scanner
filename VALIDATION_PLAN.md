# Regime-Aware Swing Momentum Scanner — Validation Plan

**Primary phase:** 2G Historical Validation / Backtesting  
**Status:** P2G.1 accepted. P2G.2 engineering through Gate 4 authorized. Gates 5–6 await separate authorization.

## Objective

Determine whether the engine has measurable trading edge.

The goal is not to prove current rules correct. The goal is to discover what works, in which regimes/setups, with what expectancy, risk and execution-capture rate.

## Validation principles

1. No look-ahead bias
2. Completed-session data only
3. Point-in-time universe where practical
4. Point-in-time event data where practical
5. Separate signal date from outcome window
6. Validate Candidate and Entry Quality separately
7. Do not tune on the final holdout sample
8. Keep validation and calibration separate
9. Record data-provider confidence
10. Preserve UNKNOWN/failed states rather than silently filling them

## Validation layers

### A — Data Reliability
- bar completeness
- session accuracy
- timestamps
- corporate actions
- provider agreement
- volume consistency

### B — Signal Quality
- Candidate Quality
- Entry Quality
- Actionability
- setup classification

### C — Trade Outcome
- R return
- MAE
- MFE
- stop-out rate
- T1/T2 hit
- time-to-target

### D — Execution Capture
- signal capturability
- slippage
- missed triggers
- Missed Opportunity R

## Variables to test

### Candidate features
- structural trend
- RS level
- RS direction
- stress resilience
- liquidity
- durability

### Entry features
- absolute momentum
- momentum change
- setup type
- contextual volume
- extension
- ATR
- stop geometry
- R:R
- trigger quality

### Context features
- market regime
- event proximity
- earnings confidence
- price-data confidence
- volume-data confidence

## Primary metrics

### Return / expectancy
- Average R
- Median R
- Expectancy
- Win rate
- Profit factor

### Risk
- Max drawdown
- Average loss R
- MAE
- tail-loss distribution

### Opportunity
- T1 hit rate
- T2 hit rate
- MFE
- time-to-target

Segment by:
- Candidate grade
- Entry grade
- Action
- regime
- setup type
- extension bucket
- RS bucket
- stress resilience
- volume quality
- stop width
- event risk

## Candidate vs Entry validation

Test four quadrants:

1. High Candidate + High Entry
2. High Candidate + Low Entry
3. Low Candidate + High Entry
4. Low Candidate + Low Entry

Expected hypothesis: High Candidate + High Entry should produce the strongest actionable cohort; High Candidate + Low Entry should often improve after repair rather than be chased.

## RS Quality test

Compare current aggregate RS Edge against:

> `RS Level + RS Direction + Stress Resilience`

Stress windows:
- 6 sessions
- 10 sessions
- 12 sessions

Leading hypothesis: **10 actual stress sessions**.

Stress metrics:
- Beat Rate
- Downside Capture
- relative drawdown
- tail resilience

## Contextual Volume test

Compare simple volume ratio against setup-aware interpretation:
- breakout expansion
- pullback contraction
- consolidation dry-up
- reversal/repair expansion
- breakdown expansion

## Absolute vs Relative Momentum test

Compare:
- absolute momentum only
- relative momentum only
- separated features
- current blended architecture

## Extension / No-Chase test

Current frozen rule: >8% above EMA20 or RSI >=75.

Test extension buckets:
- <=2%
- 2–4%
- 4–6%
- 6–8%
- 8–10%
- >10%

Measure forward expectancy, MAE, MFE and stop-out rate.

## Stop geometry test

Current hard cap: **10%**.

Test:
- stop %
- stop distance in ATR
- setup-adjusted stop width

## Forward Test Lab

Required fields:
- signal date/time
- candidate grade
- entry grade
- action
- trigger
- planned entry zone
- actual fill/no fill
- stop
- targets
- outcome
- missed-opportunity reason

Required metrics:
- Signal Capture Rate
- Missed Opportunity R
- fill slippage
- trigger latency
- invalidated-before-entry rate

## CF Case Study #001 integration

CF proved:
- signal found
- actionability passed
- trigger identified
- opportunity missed

Therefore:

> **Signal Quality ≠ Execution Capture**

Do not reduce standards to improve capture. Improve execution architecture.

## Staged execution research

> ACTIONABLE-A — Starter  
> ACTIONABLE-B — Add  
> ACTIONABLE-C — Full Trigger

Test:
- starter usefulness
- add timing
- max chase/fill limits
- fixed total portfolio risk

## Sample discipline

Suggested structure:
- development sample
- validation sample
- final holdout sample

Avoid repeated tuning on the same full history.

## Calibration gate

Phase 2H begins only when:
- data reliability acceptable
- enough historical observations exist
- forward-test process running
- P1 hypotheses have measurable results
- parameter changes are statistically/economically justified

## Final Phase 2G outputs

1. feature-performance tables
2. regime-performance tables
3. setup-performance tables
4. Candidate vs Entry matrix
5. RS-quality study
6. Contextual Volume study
7. extension/no-chase study
8. stop-geometry study
9. data-confidence study
10. execution-capture study
11. evidence-backed calibration candidates for Phase 2H

Every conclusion should be classified as:
- validated
- inconclusive
- rejected
- future research

## P2G.1 offline validation archive

**P2G.1 acceptance establishes the validation infrastructure. It does not establish complete historical point-in-time data coverage or a statistically validated trading edge.**

Use a Git checkout with the repository requirements installed. Prepare an evidence bundle as JSON with keys `context`, `rosters`, `members`, `bars`, and `events`. The executable synthetic example is `bundle()` in `tests/test_validation_archive.py`. From the repository root:

```sh
python validation_store.py validation.sqlite --capture bundle.json
python validation_store.py validation.sqlite --verify SNAPSHOT_ID
python validation_store.py validation.sqlite --export SNAPSHOT_ID > snapshot.json
```

Use the capture command with `--supersedes PREVIOUS_ID` to link a correction. Verification reloads the selected inputs and calculates the entire snapshot again offline. Retain the database on persistent storage. A consistent SQLite backup or exported JSON preserves the full manifest, selected inputs, and outputs. Keep validation files outside the live scanner state directory.

- Supply the actual Git commit of the scanner/replay code. The entry point compares the executable source files to the named revision before launching an isolated worker. Use the same dependencies to reproduce the identity.
- The context fixes the UTC cutoff, XNYS trading date, inclusive history start, universe ID, and capture configuration. Match the actual per-symbol and benchmark warm-up histories used by the live scan, including VIX history. Coverage requires SPY history for its 126-session return.
- Each input carries a source, timezone-aware availability and retrieval timestamps, and POINT_IN_TIME, RECONSTRUCTED, or UNKNOWN evidence status. Availability denotes when this particular version was demonstrably available. For retrospective research with an assumed cutoff, explicitly mark reconstructed evidence. Unknown availability cannot support an as-of join. Omit unavailable inputs and retain their roster members as missing. Retain dated source records independently. Source assertions in imported JSON require upstream verification.
- Bars declare the adjustment basis, adjustment evidence vintage, provenance, adjustment availability, feed, provider, and either an exchange-close timestamp or a dated session label. A later-adjusted series requires reconstructed status. Use the live provider roles. Archive imports do not promote providers. Symbol histories and benchmark inputs must use the same price basis as their live equivalents for a parity comparison.
- Membership is keyed by stable instrument ID, universe and effective start; effective end is exclusive. Record ticker histories as successive intervals. For genuinely unknown roster size use incomplete coverage. A complete roster lists expected security IDs and identifies its source and vintage. List suspended, delisted and unavailable instruments explicitly where relevant to that session.
- Event revisions carry the contemporary earnings schedule and certainty, including known future scheduled events. Market-wide rows preserve price readiness separately from the event assessment. Missing evidence yields UNKNOWN. Event-safe fills or trades cannot be inferred.
- The archive saves one immutable record per manifest hash, including input hashes, dependency versions, source commit, calendar, configuration, coverage and signal hash. Every expected member has a row or a missing-member reason. Inspect ranking completeness and evidence class before pooling observations. Partial ranks describe only the observed cross section.
- Lifecycle storage is independent. P2G.1 captures no subsequent outcomes. Acceptance uses synthetic parity, cutoff, immutability, corruption, restore and network-denial tests; real historical point-in-time coverage is a separate data-acquisition question.

## P2G.2 engineering capture

Use a clean Git checkout and its installed requirements. The frozen contract is
[P2G2_MEASUREMENT_POLICY.md](P2G2_MEASUREMENT_POLICY.md). Only synthetic engineering
inputs are supported. Select an immutable source snapshot. Keep the outcome database
separate from the signal database and live scanner storage.

```sh
python historical_outcome_store.py capture signals.sqlite outcomes.sqlite SNAPSHOT_ID synthetic-bundle.json
python historical_outcome_store.py verify outcomes.sqlite OUTCOME_ID
```

The capture command returns the ordered list of exact outcome IDs. Keep this list
with the registration for engineering replay. A bundle has a registration with scope
`synthetic-engineering`, UTC cutoff and three inclusive date intervals (`development`,
`validation`, `holdout`), and an artifacts mapping keyed by every snapshot security ID.
Each artifact holds base64 original JSON bytes and their SHA-256. It supplies a single
source/vintage ledger with bars, action coverage, actions, aliases, terminal evidence,
gaps and an optional frozen plan. See the executable examples in
`tests/test_historical_outcomes.py` and `tests/test_historical_outcome_store.py`.
An empty member ledger preserves denominator rows. Input OHLC must be raw regular-session
USD. Recover vendor-adjusted prices independently before import. Keep the original
vendor evidence upstream; only synthetic ledger bytes are exercised in engineering.

To correct previously recorded logical keys, pass `--parents parents.json --reason TEXT`.
The mapping uses SHA-256 of canonical logical keys and the prior exact IDs.
Divergent children stay visible in the corrections table. Pin the ID you intend
to verify. Use `verify ... --as-of UTC_TIMESTAMP` to require that the record already
existed at that time. Replay requires the original calculation checkout and dependencies.

Gate 4 covers synthetic engineering only. No historical cohort has been qualified.
