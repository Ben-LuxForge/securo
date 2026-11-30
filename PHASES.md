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

## Phases

| Phase | Branch | Version | Status | Pull request |
| --- | --- | --- | --- | --- |
| Wave 1 | `Dev` (no application code) | 0.0.1 | Done; go for LuxRail with conditions; 24-hour soak re-check owed | none (committed straight to `Dev` on approval) |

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
