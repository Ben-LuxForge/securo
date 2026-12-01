# L0004. The contribution engine

- Status: Accepted (LuxForge fork)
- Date: 2026-12-01
- Builds on: [L0002](0002-periods-and-commitments.md), [L0003](0003-income-pots-and-the-pot-ledger.md)

## Context

The household needs to know, each month, what each person should bear of the household's costs
and what they still have to transfer into the pool (proposal section 6). The arithmetic must be
exact to the penny and give the same answer every time. It must never be decided by a model or
an outside service.

## Decision

- **A pure engine** (`app/household/engine.py`). It takes plain dataclasses of integer pence and
  returns a result object. It imports nothing from the database, the clock or the network, and
  uses no randomness. A test parses its imports to keep it that way.
- **Two stages, kept apart (I5).**
  - Stage 1, responsibility: T = H − Fu, where Fu = min(F, H), shared by one of five methods:
    - A, fixed split (default 55/45 for two people, G3);
    - B, weighted by income;
    - C, equal remaining disposable;
    - D, percentage remaining disposable;
    - E, fixed amounts, with an explicit difference line Δ.
  - Stage 2, settlement: Rem = R − X − K + Q + CF. A positive Rem is a transfer into the pool; a
    negative one is a reimbursement from it.
  - Credits never change responsibility.
- **Rounding.** Methods A to D are worked out exactly as fractions, then shared out in whole
  pence by largest remainder. Ties go to the person added first. ΣR = T to the penny.
- **Negative shares are shown, never clamped.** Methods C and D can give a negative share. That
  is `METHOD_NEGATIVE_RESPONSIBILITY`, which blocks; the person decides what to do.
- **Exceptions.** The codes are:
  - blocking: `MISSING_INCOME`, `HOUSEHOLD_SHORTFALL`, `METHOD_NEGATIVE_RESPONSIBILITY`,
    `FUNDS_EXCEED_UNALLOCATED`, `REIMBURSEMENT_CASH_SHORT`, `CONSERVATION_FAILED`;
  - warning: `MEMBER_SHORTFALL`;
  - information: `FUNDS_EXCEED_H`, `HOUSEHOLD_SURPLUS`.
- **Every run checks itself.**
  - I1: ΣR + Δ = T.
  - I2: 0 ≤ T ≤ H.
  - I3, pool conservation: Fu + ΣK + ΣRem⁺ − ΣRe + Δ = H_pool + ΣQ + ΣCF.
  A failure is `CONSERVATION_FAILED`. It means a bug, so it blocks and cannot be overridden.
  The result carries a SHA-256 hash of its inputs and shares (I8).
- **Where the inputs come from** (`app/household/contribution.py`, read only):
  - B: included income for the month (the recorded actual, else the expected amount in force),
    plus payroll deductions that pay household commitments. A recorded payslip deduction replaces
    the expected one before approval, and the difference is listed (6.4).
  - E: income from sources that are not included.
  - P: personal commitments.
  - H: household commitments due this month, after overrides, other than pot-funded ones, plus
    each pot's planned monthly allocation.
  - X: payroll deductions for household commitments, and household commitments a person pays
    from their own accounts.
  - K, Q and CF are 0 until the planner records settlements (Wave 6).
  - F is given by the caller and checked against unallocated cash.
- **Method per month (hh_0005).**
  - `hh_method_policy` lets a draft month use its own method (G3). It is append-only: the highest
    revision wins, and `clear` returns to the household default.
  - `hh_settings.personal_in_basis` is the G4 alternative: methods B to D use B − P. A month can
    override it.
  - Parameters are `{"shares": {participant: basis points}, "fixed": {participant: pence}}`.
    Settings written before this held method A's shares directly, and they are still read.
- **API.**
  - `GET /api/household/plan/{month}/calculation?funds_pence=` returns the inputs, the lines
    behind H, the policy used and the result. It writes nothing and opens no month.
  - `PUT /api/household/plan/{month}/method` sets or clears a month's method. It takes an
    idempotency key, writes an `hh_event`, and is refused once the month is approved.
  - A policy the engine cannot use (shares not adding up to 100%, a missing fixed amount, someone
    who is not a contributor) is refused with `HH_POLICY` when it is set.

## Consequences

- The engine does not store results. Approval, and the stored plan snapshot it freezes, come with
  the planner (Wave 6). So do the carry-forward at close (`engine.carry_forward`, V5b) and the
  choices that resolve a blocking exception.
- A payroll deduction for a commitment that is skipped this month still counts as a direct
  payment. The planner's reconciliation will show it.

## Enforced by

`backend/household_tests/test_engine.py`:
- worked examples V1 to V11, to the penny;
- property tests over 10,000 generated households (two to five people, every method) checking
  I1 to I3, I5, the settlement formula and I8 determinism;
- rounding within a penny of exact;
- bad policies refused;
- no imports from the database, the clock or the network.

`backend/household_tests/test_contribution_postgres.py`:
- V1, V3 and V7 built from stored rows over the API;
- a month's own method, replay of a repeated idempotency key, `clear`, and audit events;
- refused policies, and the lock on approved months;
- method C with and without the G4 setting;
- a recorded payroll actual, pot allocations and pot-funded spending;
- no contributors, and workspace isolation.
