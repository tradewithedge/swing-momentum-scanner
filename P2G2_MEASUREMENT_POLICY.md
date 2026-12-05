# P2G.2 measurement policy v1.0

Frozen engineering contract. Original bytes of this UTF-8 file identify the policy.
B. Forward measurement contract
 Window and reference price
 Let S0 be the frozen signal’s completed XNYS session. S1 is the next scheduled XNYS session. The reference
 P is the first regular-session open reported by the declared daily OHLC source for S1, with P > 0. No
 premarket, signal close, next available quote or assumed fill. The signal cutoff must precede the S1 open;
 otherwise flag LATE_SIGNAL and withhold prospective labels.
 For h = 5, 10, 20, use exactly S1 through Sh, inclusive. The endpoint is the regular-session close of Sh. S1
 counts as one; weekends and holidays count zero; an early close counts once. Use one pinned XNYS
 calendar. A suspension does not move the endpoint.
 Replacement for the ambiguous page 4 test
 “Every bar used for reference, endpoint, MAE or MFE must have a session strictly later than S0 and no later
 than Sh. The expected session list is exactly [S1, …, Sh].” The signal snapshot may legitimately use S0 and
 older bars. Test a normal week, a holiday, and an early close; assert the exact session IDs. Poison S0’s OHLC
 in the forward input and assert identical outcome values for a fixed snapshot. Reject a supplied S0 bar
 represented as S1.
 Returns and excursions
 Use prices expressed per S1 share under section C. Raw price return = C_h/P − 1. Direction d = +1 long, −1
 short. Signed return = d × raw return. For short this is (P − C_h)/P on initial reference value. A missing direction
 still allows raw return; directional fields are null.
 Let H and L be the maximum high and minimum low across S1…Sh. For long: MFE = max(0,H/P − 1); MAE =
 min(0,L/P − 1). For short: MFE = max(0,1 − L/P); MAE = min(0,1 − H/P). Both include S1 and Sh. Store
 fractions; display percent. Example: P=100, H=110, L=90, C5=95 gives raw −5%, short +5%, and short
 MAE/MFE −10%/+10%.
 Missing and unfinished windows
 Validate each horizon independently. Require a valid regular-session OHLC bar on every scheduled session,
 consistent identity and price basis, and verified action coverage. Missing S1 open makes all horizons
 unavailable. An interior gap censors each affected horizon; an incomplete 20-session window never
 suppresses a valid 5-session result. Persist expected/observed dates, missing dates, cause, and last verified
 session. No filling, shortened windows, or carrying prices forward. Unmatured windows are PENDING; elapsed
 windows with insufficient evidence are CENSORED. Both retain null numeric labels and stay in denominator
 reports.

C. Price basis, actions and modeled plans
 Price return policy
 Use regular-session, as-traded, USD OHLC with a declared source and session convention. Convert each
 subsequent price to S1 share units by multiplying by cumulative verified new-shares/old-shares ratios effective
 after the S1 open and by that bar. If S1 opens post-split, its factor is one. Apply the same factor to O/H/L/C.
 Example: a 2-for-1 split between S1 open 100 and endpoint close 51 yields +2%. Reverse splits follow the
 same rule.
 Dividends are excluded, including special cash dividends. The ex-dividend price move remains in the price
 return. No reinvestment, short dividend debit, fees, borrow, spread or slippage. Total-return and net-P&L fields
 stay unavailable in v1. A vendor-adjusted series requires a documented basis and reversible factors that
 reconstruct the raw prices against independent evidence. Otherwise retain it as reconstructed research input
 only; no qualified return. Never mix adjusted close with raw O/H/L.
 Actions and termination
 Maintain announcement, effective and publication times, terms, stable IDs and revisions. Admit outcome
 evidence only by the declared outcome evidence cutoff; never send it back into the signal. A ticker rename may
 continue across a verified one-to-one identity link. Suspensions, spinoffs, mergers, security conversions and
 delistings that break comparable prices censor affected standard horizons. Never splice in an acquirer or
 assume a zero, last-close or cash fill. For an evidenced cash merger or liquidation, store the dated
 consideration as separate terminal evidence; exclude it from standard price-return and modeled-trade
 aggregates. Record unresolved terms explicitly.
 Trade-plan eligibility and execution model
 Require an immutable plan linked to the signal, available by its decision cutoff, with direction, price/event
 clearance, approved stop, explicit executable entry instruction, and a target. WAIT, readiness-only and absent
 plans yield NO_VERIFIED_PLAN. For v1 model only a plan explicitly authorizing S1 regular open subject to its
 entry range. Model fill at P when P is in the inclusive range, risk and target geometry are valid and the approved
 plan constraints still hold. An out-of-range open is NO_FILL. Unsupported order types, ambiguous instructions
 or unverified split translation of levels produce no trade R.
 Use initial risk r = |P − initial stop| > 0. Use the plan’s first target for a full modeled exit; no scaling or trailing.
 Evaluate each horizon independently until first stop, target or Sh close. From S2 onward a gap through an exit
 level exits at the open; otherwise a single intraday touch exits at the level. Both levels touched with no known
 order yields AMBIGUOUS and null realized R. End-of-horizon exit uses Sh close. R = d × (exit − P)/r. Daily-bar
 trade MAE/MFE in R use signed adverse/favorable price distances divided by r while exposed. Use all full
 holding bars; on an open exit include only the open. On an intraday exit, report exact excursions only where
 order is provable; otherwise store null with ambiguity reason. Never count post-exit extrema. A verified earlier
 exit stays resolved despite a later missing bar.

D. Immutable identity and engineering gates
 Identity, revision and replay
 Logical key = signal snapshot ID + stable security ID + output type + horizon + plan ID (or explicit null). This
 groups comparable revisions; it cannot overwrite them. Freeze the policy as a versioned, canonical document
 covering formulas, eligibility, rounding, calendar and statuses. Use decimal inputs and exact ratios; serialize
 fractions and R rounded once to 12 decimal places, half-even. Reject NaN and unzoned times.
 Outcome ID = SHA-256 of a canonical manifest containing the logical key, signal hash, policy version and
 SHA-256, outcome calculation commit and source hashes, dependency/calendar versions, outcome evidence
 cutoff and evidence-bundle hash. Hash original artifact bytes individually. Separately hash ordered normalized
 bars, actions, aliases, terminal records, plan evidence and explicit gaps. Bind those hashes and source/version
 metadata in the bundle. Sort keys and record order by declared stable keys; use UTF-8 JSON, fixed decimal
 strings and UTC timestamps. Hash the full result payload independently and verify both on read.
 For an identical ID and identical payload, saving is idempotent. An identical ID with a different payload fails and
 is quarantined. A correction creates a new evidence vintage and outcome ID, plus a link to the superseded ID,
 source revision, reason and recording time. Save row and link atomically. Concurrent divergent corrections
 must remain visible for resolution. Never delete the former result or silently choose the latest in an as-of
 release. Pin exact IDs in every release manifest.
 Gate 1 — Freeze the contract before outcomes are inspected
 Approve sections B–D and hand-worked examples. Pre-register development, validation and untouched
 final-holdout boundaries before opening outcome distributions. Exclude windows crossing boundaries. Freeze
 cohort denominators and declared outcome cutoff selection for each run.
 Gate 2 — Prove arithmetic and decision states
 Pass exact session-list, S0 contamination, long/short, 5/10/20, signed excursion, split/reverse split, dividend,
 merger, terminal loss of coverage, delayed signal, missing open/interior/endpoint, gap, touch, double-touch,
 no-fill and expiry tests. All expected nulls and reason codes must match. Every modeled trade with R must
 resolve to one eligible frozen plan.
 Gate 3 — Prove isolation and reproducibility
 Two clean offline runs on the same manifest yield identical IDs and canonical outputs. Test duplicate and
 concurrent writes, tampering, correction history, historical as-of retrieval, and network denial. Changing a later
 vintage never changes the prior outcome or P2G.1 signal. Every exact release ID replays or fails with the
 specific missing evidence.
 Gate 4 — Engineering acceptance
 All 37 baseline tests and all new tests pass, with the 24 lifecycle regressions intact. Independently run scanner
 smoke and schema-v1 restore; compile changed Python and check the full diff for whitespace. Record
 commands, counts, tested SHA, policy hash and frozen-file diff. Gate 4 establishes engineering verification
 only. It establishes neither historical PIT coverage nor a statistically validated trading edge.

## Binding clarifications

For session i use F_i = product(new_shares / old_shares), taken once per unique verified split
effective at a regular open strictly after the S1 open and no later than the open of i.
F_1 = 1. P = raw_open_1. Multiply every raw O/H/L/C by F_i. A split at S1 is already in
P and all S1 observations. Pre-S1 plan levels in S0 share units must be divided by the
verified S1 new/old ratio before checking the entry, stop and target. No factor inferred
from price jumps. Intraday or conflicting effective times block comparison. Reject mixed
or adjusted input unless it has been independently restored to documented raw observations
before import. Require one authenticated source ledger per capture, including coverage
when there are zero actions. An alias requires a verified one-to-one identity. Evidence
admitted at the outcome cutoff never updates the signal archive.

For high H, low L and open P on the S1 basis:
long MFE = max(0,H-P)/P; long MAE = min(0,L-P)/P.
Short MFE = max(0,P-L)/P; short MAE = min(0,P-H)/P.
Trade excursions replace P in the denominator with initial risk, using only prices while exposed.
For P=100,H=112,L=95, long MFE/MAE = +0.12/-0.05 and short = +0.05/-0.12.

Run registration records ordered disjoint development, validation and holdout intervals,
a fixed evidence cutoff, and one expected price and one plan row per horizon per selected
archived member, including unresolved rows. Classify S0 and Sh in the same interval;
otherwise mark OUTSIDE_SPLIT. Holdout remains sealed in this engineering runner.
Only synthetic engineering inputs are authorized. Gate 5/6 dates and cohorts are unassigned.
