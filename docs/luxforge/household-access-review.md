# Household access review

- Date: 2026-12-03 (Wave 9)
- Scope: every route under `/api/household` (49 method-and-path pairs), the household tables and
  the household jobs.
- Result: no finding needs a change. Two observations are recorded at the end.

## How a request is checked

Every household route goes through Securo's own sign-in and workspace resolution. Nothing in the
household package resolves a user or a workspace by itself.

| Guard | What it requires | Used by |
| --- | --- | --- |
| `current_workspace` | Signed in, and a member of the workspace named by `X-Workspace-Id` (Securo ADR 0002) | `GET /settings` |
| `household_reader` | The above, and the module on for the workspace (404 `HH_MODULE_OFF` otherwise, like Securo's module gate) | every other read (17 routes) |
| `household_writer` | `current_writable_workspace` (owner, manager or editor; Securo ADR 0003), and the module on | every write but settings (30 routes) |
| `settings_writer` | `current_writable_workspace`, and owner or manager | `PUT /settings` |

Further checks inside the services:

- Approving, revising and closing a month need an owner or manager, or, with "all contributors"
  on, a contributor with a sign-in (L0005, G6).
- Every mutable row carries `row_version`; a stale write gets 409 `HH_STALE`.
- Every write takes an `Idempotency-Key`; a repeat with another body gets 409.
- Every write records an `hh_event`.

## The routes

| Method | Path | Guard |
| --- | --- | --- |
| GET | `/api/household/settings` | any member |
| PUT | `/api/household/settings` | owner or manager |
| GET | `/api/household/participants`, `/accounts/{id}/ownership`, `/periods`, `/commitments`, `/commitments/candidates`, `/income`, `/pots`, `/pots/{id}`, `/money`, `/plan/{month}`, `/plan/{month}/calculation`, `/debts`, `/debts/{id}`, `/debts/{id}/forecast` | reader |
| POST, PATCH, PUT, DELETE | `/api/household/participants[/{id}]`, `/accounts/{id}/ownership`, `/periods/{month}` | writer |
| POST, PATCH | `/api/household/commitments`, `/commitments/adopt`, `/commitments/{id}`, `.../versions`, `.../overrides`, `.../release` | writer |
| POST, PATCH | `/api/household/income`, `/income/{id}`, `.../versions`, `.../actuals`, `.../deductions` | writer |
| POST, PATCH | `/api/household/pots`, `/pots/transfer`, `/pots/{id}`, `.../targets`, `.../entries`, `/pot-entries/{id}/reverse` | writer |
| PUT, POST | `/api/household/plan/{month}/method`, `.../approve`, `.../revise`, `.../close`, `.../decisions`, `.../settlements`, `/settlements/{id}/reverse` | writer (and approver for approve, revise and close) |
| POST, PATCH | `/api/household/debts`, `/debts/{id}`, `.../terms`, `.../statements` | writer |

## Data boundaries

- **Every household table** has a `workspace_id`.
  - References between household tables are composite `(workspace_id, id)` foreign keys, so they
    cannot cross workspaces.
  - References to Securo rows are checked by the `hh_check_workspace` trigger.
  - Row security policy `hh_workspace` is on every table (ADR 0043). The schema test enforces all
    three for every table, including the Wave 6 and 7 tables.
- **A move on Securo's side** (an account moved by bank sync, a member removed) is found by the
  nightly integrity job (L0008). Approval is refused while it stands.
- **The jobs** read `hh_enabled_workspaces()` and then work one workspace at a time through Securo's
  row-security session makers, so with row security on a job sees one workspace at a time.

## Enforced by

`backend/household_tests/test_access_postgres.py` walks the router, so a new route is covered
without editing the test. For every route it checks that:

- the route resolves the workspace, and every write has the writable-workspace gate;
- a viewer gets 403 on every write;
- a user from another workspace gets 403 or 404;
- with the module off, only settings answer (404 `HH_MODULE_OFF` otherwise);
- signed out, the route answers 401.

## Observations (no change made)

1. **Responsibility is not privacy (3.7).** Every member of a workspace, viewers included, can read
   every participant's income, pots, debts and transfers. This is Securo's model and the proposal's
   decision, and the settings page says so in plain words. Money someone wants kept private belongs
   in their own workspace.
2. **Household routes are left out of the published API schema** (`include_in_schema=False`), so
   Securo's contract sweep (`tests/api_contract`) does not see them. The access test above stands
   in for it for these routes. Access tokens cannot reach them either: Securo closes new routes to
   tokens until they are mapped (ADR 0012), and none are mapped.
