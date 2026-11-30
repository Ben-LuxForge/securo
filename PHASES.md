# Phase Ledger

Handoff record for agent work in this repository, as required by LuxForge
[AI Agent Governance](https://github.com/LuxForge-ltd/pillars/blob/main/standards/ai-agent-governance.md#phase-ledger).
Read this before starting work; update it as part of each approved commit.

- Repository: `Ben-LuxForge/securo` (fork of `securo-finance/securo`)
- Integration branch: `Dev`
- Upstream tracking branch: `upstream-main`
- Current version: see `VERSION`

## Approved Plans

### Wave 1: baseline Securo deployment and validation

- 2026-11-30 16:17 UTC, Ben approved Wave 1 on a decision card in the Luxhome project chat
  (relayed by the coordinator). 2026-11-30 16:31 UTC, Ben in the Luxhome project thread:
  "go securo wave 1".
- The plan (section 13 of the revised Household proposal): prove that unmodified Securo v0.23.0
  runs, backs up, restores and upgrades on LuxRail as a dev project with synthetic data only;
  create `upstream-main` (tracking upstream `main`) and `Dev` (from tag `v0.23.0`); add
  `LUXFORGE.md`, `VERSION` and this ledger; run checks W1 to W8 and report go or no-go.
- Not covered: any change to Securo application code, real personal or financial data, public
  domains, Cloudflare or DNS changes, other LuxRail projects or LuxRail itself.

### Wave 2: household module foundations (phase 01)

- 2026-11-30 17:54 UTC, Ben in the Luxhome project thread: "since securo wont touch my foundry
  (will it??) we can go ahead and dev". Confirmed in reply that Securo has no Foundry dependency.
  The coordinator recorded this as a freeze exception for Securo only.
- The plan: Wave 2 "Foundations" as in sections 3, 4.1 (Wave 2 tables), 4.3 (hh_0001), 9 and
  12 of the revised Household proposal:
  - `HOUSEHOLD_ENABLED` and `ModuleId.HOUSEHOLD`, off by default;
  - `backend/app/household/` with upstream hooks 1, 2, 3 and 7;
  - a second Alembic chain with `hh_0001` (settings, participant, ownership, event, idempotency);
  - workspace-isolation constraints and triggers, and row security;
  - a migrate and start-up wrapper;
  - a minimal API with audit events, idempotency keys and row versions;
  - household tests and an ADR.
- Not covered: deploying to the LuxRail `securo` project, frontend changes, later waves'
  tables, Foundry, real data, AI in any calculation.

## Phases

| Phase | Branch | Version | Status | Pull request |
| --- | --- | --- | --- | --- |
| Wave 1 | `Dev` (no application code) | 0.0.1 | Done; go for LuxRail with conditions; 24-hour soak re-check owed | none (committed straight to `Dev` on approval) |
| 01 (Wave 2) | `phase-01-household-module-foundations` | 0.0.2 | Committed; pull request into `Dev` open, merge awaiting approval | opened on approval |

## Log

- 2026-11-30 16:33 UTC: pushed `upstream-main` (upstream `main` at the time) and `Dev`
  (`328c190`, tag `v0.23.0`) to the fork. No commits.
- 2026-11-30 16:35 UTC: LuxRail project `securo`, environment `dev`, created on VM 105.
  Details and check results in `L:\LuxForge\securo-wave1-report.md` on Joyeuse.
- 2026-11-30 ~17:40 UTC: Wave 1 reported (W1 to W8). Go for LuxRail, with the Celery worker
  inside the backend container, PostgreSQL 17 and a TCP probe listener for beat.
- 2026-11-30 17:42 UTC, Ben in the Luxhome project thread: "YES, dreadnaught (once ready),
  later, yes". This approves committing these three files and pushing them to `Dev`; the
  nightly database dump runs from Dreadnaught once that host is ready; the LuxRail import and
  health-check fixes wait; the 24-hour soak is re-checked on 2026-12-01 around 17:30 UTC.
- 2026-11-30 17:58 to 18:58 UTC: Wave 2 built on `phase-01-household-module-foundations`. Checks
  on Kemel, PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 42 passed;
  - ruff and ty: clean;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline),
    3 skipped;
  - upstream backend, module on: 10174 passed, the same 2 failed, 3 skipped (5 extra
    write-gate cases for the household routes);
  - frontend: 2457 of 2457.
  Throwaway database and network removed.
- 2026-11-30 19:09 UTC, Ben in the Luxhome project thread: "yes commit" (answering "commit
  Wave 2, push the branch and open a pull request into `Dev`?"; also given on a decision card at
  18:53 UTC). Approves committing Wave 2, pushing `phase-01-household-module-foundations` and
  opening a pull request into `Dev`. Merging still needs his word.
