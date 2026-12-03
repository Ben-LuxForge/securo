# L0005. The month planner: approval, revisions, settlements and the close

- Status: Accepted (LuxForge fork)
- Date: 2026-12-02
- Builds on: [L0004](0004-contribution-engine.md)

## Context

The engine (L0004) calculates a month. The household also needs to:

- agree on a calculation and keep it;
- change it later without losing what was agreed;
- record what really happened;
- close the month, carrying each person's difference into the next one.

The proposal sets this out in sections 3.2, 3.6, 6.3, 6.4, 8.1 and 8.3.

## Decision

- **Tables (hh_0006).** All are append-only.
  - `hh_plan_revision`: a frozen calculation, with:
    - its inputs hash and the engine version;
    - the method, funds and totals;
    - the whole calculation as shown.
    `kind` is `agreed` (the first approval, one per month), `revised` (each later approval) or
    `closing` (one per month).
  - `hh_plan_line`: one row per person per revision. A closing revision also holds the person's
    carry-forward into next month.
  - `hh_settlement`: a Securo transaction linked to what it settles:
    - `transfer`: a person paying into the pool (K);
    - `pool_paid_personal`: the pool paying someone's personal cost (Q);
    - `commitment`: a household bill paid;
    - `reimbursement`: the pool paying a person back.
  - `hh_approval`: one user's approval in one approval round.
  - `hh_exception_resolution`: a decision (accept, defer, adjust) on one exception, valid only for
    the calculation it was made on.
- **A month only moves forward.** The order is draft → approved → revised → approved → closed. A
  trigger refuses any other change (`HH_PERIOD_STATUS`). A month can be edited (method, overrides,
  exception decisions) only while it is draft or revised.
- **Approval (3.6).**
  - The request carries the inputs hash the user saw.
  - The service locks the month row, checks the month is still draft or revised, recalculates,
    and compares hashes.
  - If someone else approved first, it answers `HH_ALREADY_APPROVED` with the approved plan. If the
    figures changed, it answers `HH_PLAN_CHANGED` with the new ones.
  - Blocking exceptions and warnings need a decision first (`HH_PLAN_BLOCKED`). Only
    `METHOD_NEGATIVE_RESPONSIBILITY`, `HOUSEHOLD_SHORTFALL` and `MEMBER_SHORTFALL` can be accepted.
    The others must be fixed.
  - Who approves (G6): by default one owner or manager. With "all contributors" on, every
    contributor with a sign-in must approve the same figures; the month is approved when the last
    approval lands (202 until then).
- **Revisions (8.3).**
  - `revise` reopens an approved month. Approving again writes a `revised` revision.
  - The `agreed` revision is never changed, so the agreed view stays as it was.
- **The five views (8.1).** `GET /api/household/plan/{month}` returns, per person:
  - agreed: the first agreed revision;
  - current: the latest revision, or a live calculation while draft or revised;
  - actual: from settlements;
  - outstanding: R − X − K + Q + CF on actual figures, less reimbursements paid;
  - variance: current and actual against agreed.
  It also returns each household bill's due, paid and outstanding amounts, the settlements, the
  revisions, and, while editable, the exceptions with their decisions and the current inputs hash.
- **Settlements (3.2, 8.3).**
  - A settlement claims its transaction under the same lock row as pot entries
    (`hh_txn_claim`). The commit-time backstop now counts settlements and pot entries together.
  - A transaction settles a given target once at a time (`HH_ALREADY_SETTLED`). This is checked
    under the claim lock, counting reversals.
  - Undo is always a reversal row, in draft and approved months alike. A reversal gives its claim
    back.
  - A closed month takes no settlements or reversals.
  - **Departure from the proposal.** The proposal states this rule as a unique index. A unique
    index would also block recording the right amount after a reversal, so the rule is kept in the
    service instead.
- **Before and after approval (6.4).**
  - Before approval, the live calculation counts transfers already made (K) and pool-paid personal
    costs (Q) from settlements, and last month's carry-forward (CF) from its closing revision.
  - A bill paid by payroll costs what payroll took: a payslip deduction of £410 for a £400 car
    makes H £3,010 (V5).
  - After approval nothing is re-planned. The figures change only through a revision or at the
    close.
- **The close (V5b).**
  - Closing re-runs the month on actual figures, with the approved funds.
  - Each person's carry-forward is their remaining amount on those figures plus any reimbursement
    already paid. In V5b that is A −£4.50 and B +£4.50.
  - It is written as the `closing` revision, and next month reads it as CF.
  - Closing refuses only if an internal check fails.
- **Reserved cash (5.1).** For the current month, `GET /api/household/money` now subtracts the
  approved plan's pool-paid bills not yet settled, which completes "unallocated" from L0003.

## Consequences

- The month is not opened automatically on the 1st. Nothing in Securo runs household jobs yet, so
  the user opens it (or the first write does). A scheduled open comes with the integrity job
  (Wave 9).
- Auto-matching transactions to bills and transfers is not built. Settlements are recorded by
  hand through the API until the dashboard (Wave 8) offers matching.
- A revise reason is kept in the `period.revised` event. The new revision carries the note given
  when it is approved.

## Enforced by

`backend/household_tests/test_planner_postgres.py`:
- approval freezes the agreed plan; a stale hash is refused; an editor cannot approve by default;
- five simultaneous approvals: exactly one succeeds, and the others see `HH_ALREADY_APPROVED`;
- a revision keeps the agreed view and reports the variance;
- transfers made before approval count (V4's K);
- settlement claims, duplicates, over-claims and reversals, and isolation between workspaces;
- exception decisions, including ones that cannot be accepted;
- the V5b close and the carry-forward into next month; no settlements after the close; status
  never moves backwards; plan lines never updated;
- reserved cash;
- every contributor approving when that setting is on.

The schema, drift, chain and isolation tests cover the new tables.
