# L0008. Integrity checks, scheduled jobs and readiness evidence

- Status: Accepted (LuxForge fork)
- Date: 2026-12-03
- Builds on: [L0003](0003-income-pots-and-the-pot-ledger.md), [L0005](0005-planner-and-reconciliation.md)

## Context

The database rules (composite keys, workspace triggers, row security, append-only triggers, the
claims backstop) stop most mistakes when they are written. Some problems arrive later, from
Securo's side or from time passing:

- Securo can move an account into another workspace on bank sync, which no household trigger sees.
- A transaction's amount can be reduced below what the household has claimed of it.
- A recurring bill can be deleted.
- A member can leave the workspace.
- A closed month's inputs can be corrected afterwards.

Proposal 3.5 asks for a nightly, read-only check. Proposal 2.3 asks for the month to open by
itself, and Wave 9 asks for evidence that the module is ready: a restore drill, an access review,
a load test, and both suites on Python 3.12 and 3.13.

## Decision

- **Integrity checks** (`app/household/integrity.py`). They only read.
  - `HH_LINK_WORKSPACE_DRIFT` (blocks): a household row points at an account, transaction,
    recurring bill or group member no longer in its workspace, or at a user who is no longer a
    member. The check asks "same id, this workspace", so it works with row security on (where a
    moved row is invisible) and off.
  - `HH_OVER_ALLOCATED` (blocks): pot entries and settlements together claim more of a transaction
    than its amount.
  - `HH_CLAIM_CACHE_DRIFT` (blocks): a transaction's claim lock row (`hh_txn_claim`) does not match
    the entries it sums.
  - `HH_LINK_LOST` (warning): a commitment adopted from a Securo recurring bill that was deleted,
    still in the plan.
  - `HH_CLOSED_PERIOD_CHANGED` (warning): a closed month no longer recalculates to the hash it was
    frozen with.
- **Approval is refused** (409 `HH_PLAN_BLOCKED`, with the findings) while a blocking finding
  stands. The month page lists every finding in Review. Approval runs the fast checks only; the
  closed-month recalculation runs nightly.
- **Two jobs** (`app/household/tasks.py`), scheduled by upstream hook 4 (`app/worker.py`) only when
  `HOUSEHOLD_ENABLED` is on:
  - `open_months` runs hourly. It opens the current month, in the workspace's own time zone, if it
    is not open yet, and records `period.opened` as a system event.
  - `integrity_check` runs nightly and records what it found as one `integrity.checked` event per
    workspace.
  Both list the workspaces with the module on, then work one workspace at a time through Securo's
  row-security session makers (ADR 0043).
- **Restore drill** (`backend/scripts/household_restore_drill.py`, proposal 10.3). It compares a
  source database with a copy restored from its backup. It fails unless:
  - every `hh_` table has the same rows (counts and ordered ids, or whole rows for plan revisions,
    plan lines and events);
  - the household chain head matches;
  - sample months (each workspace's first and last closed month and its latest month) give
    identical agreed, current and actual views.
- **Load test** (`household_tests/test_load_postgres.py`): a household of three people, a dozen
  commitments of every kind, a pot and a card, run through the API for 60 months, timed. It fails
  if:
  - the 95th percentile exceeds 2 s for reading a month, or 3 s for approving or closing;
  - any month carries anything forward that it should not;
  - the integrity checks find anything at the end.
- **Access review** (`docs/luxforge/household-access-review.md`), backed by
  `household_tests/test_access_postgres.py`, which walks the router so a new route is covered
  automatically.

## Consequences

- **Backup hook 5 is not in this decision.** The in-app, per-workspace backup and restore still
  leave household tables out. Securo's coverage check only looks at its own tables, so the in-app
  backup stays consistent; it is just not complete for households. Household data is protected
  by the nightly whole-database dump, which the restore drill exercises. The hook is its own
  phase, straight after this one (see `PHASES.md`).
- **The drill here runs on Kemel**: the 5-year load-test database is dumped with `pg_dump -Fc`
  (the format the nightly job uses) and restored with `pg_restore`. The same drill runs against
  the LuxRail dev deployment's real nightly dump once the module is deployed there.
- **There is no cached pot balance yet**, so the "ledger sums equal the cached figures" check from
  3.5 applies to the one cache that exists, the claim lock row.
- **Findings are recorded as events, not as a table.** The month page and approval recompute the
  fast checks live, so nothing can go stale.

## Enforced by

- `backend/household_tests/test_integrity_postgres.py`:
  - clean data gives no findings;
  - six seeded faults are each caught by their own check: an account moved to another workspace,
    a transaction reduced below its claims, a claim record out of step, a recurring bill deleted,
    a member removed, a closed month changed afterwards;
  - approval is blocked by a blocking finding;
  - the jobs open the month once and record their findings.
- `backend/household_tests/test_load_postgres.py`: five years through the API, timed.
- `backend/household_tests/test_access_postgres.py`: every route's guards.
- `backend/scripts/household_restore_drill.py`: run on Kemel against the load test's database
  restored from `pg_dump`. A deliberately deleted row makes it fail.
