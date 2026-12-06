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

### Waves 3 onwards: the rest of the household plan

- 2026-11-30 19:25 UTC, Ben in the Luxhome project thread: "just continue dev and building - the
  soak can wait until all elements deployed". This approves working through the remaining waves of
  the revised Household proposal in order, without a new plan approval for each:
  - 3 periods and commitments;
  - 4 income, payroll, pots and savings;
  - 5 the engine;
  - 6 the planner;
  - 7 debt and interest;
  - 8 dashboard and UX;
  - 9 security, regression and readiness.
  Each wave is still reported, and committed only on Ben's approval. The 24-hour soak runs once
  the household module is deployed to LuxRail dev (LAN only, synthetic data). The soak timer
  scheduled for 2026-12-01 was cancelled.

## Phases

| Phase | Branch | Version | Status | Pull request |
| --- | --- | --- | --- | --- |
| Wave 1 | `Dev` (no application code) | 0.0.1 | Done; go for LuxRail with conditions; 24-hour soak re-check owed | none (committed straight to `Dev` on approval) |
| 01 (Wave 2) | `phase-01-household-module-foundations` | 0.0.2 | Done; merged into `Dev` | [#1](https://github.com/Ben-LuxForge/securo/pull/1), merge `a78f8cf` |
| 02 (Wave 3) | `phase-02-household-periods-commitments` | 0.0.3 | Done; merged into `Dev` | [#2](https://github.com/Ben-LuxForge/securo/pull/2), merge `0e67332` |
| 03 (Wave 4) | `phase-03-household-income-pots` | 0.0.4 | Done; merged into `Dev` | [#3](https://github.com/Ben-LuxForge/securo/pull/3), merge `ece52d4` |
| 04 (Wave 5) | `phase-04-household-contribution-engine` | 0.0.5 | Done; merged into `Dev` | [#4](https://github.com/Ben-LuxForge/securo/pull/4), merge `c8268b1` |
| 05 (Wave 6) | `phase-05-household-planner-reconciliation` | 0.0.6 | Done; merged into `Dev` | [#5](https://github.com/Ben-LuxForge/securo/pull/5), merge `a58fd68` |
| 06 (Wave 7) | `phase-06-household-debt-interest` | 0.0.7 | Done; merged into `Dev` | [#6](https://github.com/Ben-LuxForge/securo/pull/6), merge `cf09d60` |
| 07 (Wave 8) | `phase-07-household-dashboard-ux` | 0.0.8 | Done; merged into `Dev` | [#7](https://github.com/Ben-LuxForge/securo/pull/7), merge `2c35605` |
| 08 (Wave 9) | `phase-08-household-readiness-checks` | 0.0.9 | Done; merged into `Dev` | [#8](https://github.com/Ben-LuxForge/securo/pull/8), merge `bc8565a` |
| 09 (hook 5) | `phase-09-household-backup-hook` | 0.0.10 | Done; merged into `Dev` | [#9](https://github.com/Ben-LuxForge/securo/pull/9), merge `c2872c2` |
| 10 (deploy) | `phase-10-luxrail-dev-deployment` | 0.0.11 | Deployed and checked; committed, pull request open | see log |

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
- 2026-11-30 19:17 UTC: Ben merged pull request #1
  (https://github.com/Ben-LuxForge/securo/pull/1) into `Dev`. Merge commit
  `a78f8cffd7375dca10084067b9c97ba65e0f982e`. Wave 2 (phase 01, version 0.0.2) is done.
- Work items in Jira LuxForge Delivery (component `securo`):
  - epic: LFD-572;
  - Wave 1: LFD-573;
  - 24-hour soak re-check: LFD-574;
  - Dreadnaught readiness: LFD-575;
  - nightly database dump: LFD-576;
  - Wave 2: LFD-577.
- 2026-11-30 19:30 to 20:20 UTC: Wave 3 built on `phase-02-household-periods-commitments`. Checks
  on Kemel, PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 75 passed;
  - ruff and ty: clean;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline),
    3 skipped;
  - upstream backend, module on: 10181 passed, the same 2 failed, 3 skipped (12 write-gate
    cases for the household routes);
  - frontend: 2471 passed (2457 upstream, 14 household);
  - eslint clean; the build succeeds.
  Throwaway database and network removed.
- 2026-11-30 20:29 UTC, Ben, decision card in the Luxhome project thread: approved the Securo
  nightly backup plan as proposed. Astraea pulls and Joyeuse is the manual fallback. The dump
  runs at 02:15 on Dreadnaught to `/srv/spare/securo`, the pull at 03:30 into restic tagged
  `securo`, and the restore test on Sundays at 04:30 on Kemel. Nothing is built on the hosts until
  Securo has moved to Dreadnaught; each rollout step goes to Ben. Work items LFD-575 and LFD-576.
- 2026-12-01 11:31 UTC, Ben in the Luxhome project thread: "go securo backup". This approves
  rolling out the nightly backup plan's steps 2, 3 and 5. Step 4, IrHalak's prune rule, still
  needs its own approval; the rule is drafted. Done 11:35 to 11:42 UTC:
  - Dreadnaught: users `securo-backup` and `securo-pull`, `/srv/spare/securo`, the dump script
    and its 02:15 UTC timer, and the token stored root-only.
  - Astraea: the pull key, pinned host key and restic settings, all root-only, and the 03:30 UTC
    timer.
  - Kemel: the restore test and its Sunday 04:30 UTC timer.
  - First run: dump `securo-20261201T113917Z` (290,321 bytes, 75 tables), restic snapshot
    `12ff85f9` tagged `securo`, host `dreadnaught`; the restore test passed with row counts
    matching on all 75 tables. Timers enabled after the pass.
  - The dump uses LuxRail's local API, because `luxrail connect` refuses environment tokens.
- 2026-12-01 12:26 UTC, Ben in the Luxhome project thread: "go securo prune" (step 4). Done 12:30 UTC
  on the backup store (CT 102 on IrHalak):
  - `/usr/local/sbin/securo-restic-prune` with `securo-restic-prune.service` (runs as user
    `restic`) and `.timer` (Sundays 04:20 UTC, after LuxHome's 04:00 prune).
  - It forgets only snapshots tagged `securo`, keeping 14 daily, 8 weekly and 12 monthly per host.
  - LuxHome's own prune job is unchanged.
  - Dry run: keep 1 snapshot (`12ff85f9`), forget none.
- 2026-12-01 12:51 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 3, pushing `phase-02-household-periods-commitments` and opening a pull request into `Dev`.
  Merging still needs his word. The backup scripts and units (`L:\LuxForge\securo-wave1\backup\`)
  are not part of this commit; they go into the repository with the next wave.
- 2026-12-01 13:54 UTC, Ben in the Luxhome project thread: "merge 2". Pull request #2
  (https://github.com/Ben-LuxForge/securo/pull/2) merged into `Dev` at 13:54 UTC as merge commit
  `0e673321caa10e80e9641d2c4721d4b0d16e4483`. Wave 3 (phase 02, version 0.0.3) is done.
- 2026-12-01 14:00 to 14:52 UTC: Wave 4 built on `phase-03-household-income-pots`. Checks on
  Kemel, PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 98 passed;
  - ruff and ty: clean;
  - upstream backend, module off: 10168 passed, 3 failed, 3 skipped;
  - upstream backend, module on: 10191 passed, the same 3 failed, 3 skipped (23 write-gate cases
    for the household routes);
  - frontend: 2471 passed; eslint clean; the build succeeds.
  The 3 failures are the 2 known bank-sync plugin tests and `test_cash_flow_yearly_recurring`. The
  last one also fails on unmodified v0.23.0 on 1 December: it depends on the date. Throwaway
  database and network removed.
- 2026-12-01 16:45 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 4 (including `ops/backup/`), pushing `phase-03-household-income-pots` and opening a pull
  request into `Dev`. Merging still needs his word.
- 2026-12-01 20:40 UTC: Ben merged pull request #3 (https://github.com/Ben-LuxForge/securo/pull/3)
  into `Dev` as merge commit `ece52d4e815b0a9de51c6822e9f88c73a5823116`. Wave 4 (phase 03, version
  0.0.4) is done.
- 2026-12-01 20:45 to 21:26 UTC: Wave 5 built on `phase-04-household-contribution-engine`. Checks on
  Kemel, PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 124 passed (19 engine tests, including V1 to V11 and 10,000 generated
    households; 7 contribution API tests);
  - ruff and ty: clean;
  - upstream backend, module off: 10168 passed, 3 failed, 3 skipped;
  - upstream backend, module on: 10192 passed, the same 3 failed, 3 skipped (24 write-gate cases
    for the household routes);
  - frontend: 2471 passed; eslint clean; the build succeeds.
  The 3 failures are the same as Wave 4's: 2 bank-sync plugin tests and the date-dependent
  `test_cash_flow_yearly_recurring`. Throwaway database and network removed.
- 2026-12-01 21:27 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 5, pushing `phase-04-household-contribution-engine` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-01 21:30 UTC: pull request #4 (https://github.com/Ben-LuxForge/securo/pull/4) opened into `Dev`.
- 2026-12-02 19:19 UTC, Ben in the Luxhome project thread: "merge 4". Pull request #4 merged into `Dev` at
  19:20 UTC as merge commit `c8268b1655a73c3f2dd1016bdde156743ed320f2`. Wave 5 (phase 04, version 0.0.5)
  is done.
- 2026-12-02 19:23 UTC, Ben in the Luxhome project thread: "keep yourself as showing busy until you need
  input - not idle". Working note for agents; no change to scope.
- 2026-12-02 19:25 to 20:11 UTC: Wave 6 built on `phase-05-household-planner-reconciliation`. Checks on
  Kemel, PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 135 passed (11 planner tests);
  - ruff and ty: clean;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline), 3 skipped;
  - upstream backend, module on: 10199 passed, the same 2 failed, 3 skipped (30 write-gate cases
    for the household routes);
  - frontend: 2471 passed; eslint clean; the build succeeds.
  `test_cash_flow_yearly_recurring` passed today (it fails only on 1 December). Throwaway database
  and network removed.
- 2026-12-02 22:31 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 6, pushing `phase-05-household-planner-reconciliation` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-02 22:33 UTC: pull request #5 (https://github.com/Ben-LuxForge/securo/pull/5) opened into `Dev`.
- 2026-12-03 14:32 UTC, Ben in the Luxhome project thread: "merge 5". Pull request #5 merged into `Dev` at
  14:32 UTC as merge commit `a58fd682fb8033e8453c67c2c0dce6d0f93631e9`. Wave 6 (phase 05, version 0.0.6)
  is done.
- 2026-12-03 14:33 to 15:21 UTC: Wave 7 built on `phase-06-household-debt-interest`. Checks on Kemel,
  PostgreSQL 16 (pgvector), run as a non-root user:
  - household suite: 155 passed (15 interest rule tests, 6 debt API tests);
  - ruff and ty: clean;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline), 3 skipped;
  - upstream backend, module on: 10203 passed, the same 2 failed, 3 skipped (34 write-gate cases
    for the household routes);
  - frontend: 2471 passed; eslint clean; the build succeeds.
  Throwaway database and network removed.
- 2026-12-03 15:24 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 7, pushing `phase-06-household-debt-interest` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-03 15:27 UTC: pull request #6 (https://github.com/Ben-LuxForge/securo/pull/6) opened into `Dev`.
- 2026-12-03 15:36 UTC, Ben in the Luxhome project thread: "merge 6". Pull request #6 merged into `Dev` at
  15:36 UTC as merge commit `cf09d60a22ead793ac783ae1a53de2e28956c808`. Wave 7 (phase 06, version 0.0.7)
  is done.
- 2026-12-03 15:37 to 16:24 UTC: Wave 8 built on `phase-07-household-dashboard-ux`. Checks on Kemel, run as a
  non-root user:
  - household suite (PostgreSQL 16, pgvector): 155 passed;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline), 3 skipped;
  - upstream backend, module on: 10203 passed, the same 2 failed, 3 skipped;
  - frontend: 2486 passed (2471 before, 15 new household tests); eslint clean; the build succeeds and
    contains no browser-check page;
  - scripted browser check (Playwright 1.52, Chromium, 390 by 844): 24 of 24 checks passed.
  Throwaway database and network removed.
- 2026-12-03 21:03 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 8, pushing `phase-07-household-dashboard-ux` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-03 21:04 UTC: pull request #7 (https://github.com/Ben-LuxForge/securo/pull/7) opened into `Dev`.
- 2026-12-03 21:05 UTC, Ben in the Luxhome project thread: "merge 7". Pull request #7 merged into `Dev` at
  21:05 UTC as merge commit `2c356056955a38732e4082c7d93db06e40fb0cfa`. Wave 8 (phase 07, version 0.0.8)
  is done.
- 2026-12-03 21:08 UTC: asked Ben whether backup hook 5 (household tables in the in-app per-workspace
  backup) belongs in Wave 9 or in its own phase straight after; recommended its own phase. Wave 9 carries on
  without it meanwhile.
- 2026-12-03 21:06 to 22:18 UTC: Wave 9 built on `phase-08-household-readiness-checks`. Checks on Kemel, run as
  a non-root user, PostgreSQL 16 (pgvector):
  - Python 3.14: household suite 218 passed; upstream backend module off 10169 passed, 2 failed (the known
    bank-sync baseline), 3 skipped; module on 10203 passed, the same 2 failed, 3 skipped;
  - Python 3.12.12: household suite 218 passed; upstream backend module on 10203 passed, the same 2 failed,
    3 skipped;
  - Python 3.13.11: household suite 218 passed; upstream backend module on 10203 passed, the same 2 failed,
    3 skipped;
  - ruff and ty clean; frontend 2486 passed, eslint clean, build succeeds; browser check at 390 pixels passed;
  - integrity: clean data no findings; six seeded faults each caught;
  - load test: 60 months, 360 timed requests; 95th percentile 0.09 s reading a month, 0.11 s approving,
    0.07 s closing, 0.04 s recording a settlement; no findings after five years;
  - restore drill: the load test database (1.0 MB, `pg_dump -Fc`) restored with `pg_restore` into a fresh
    database; 27 household tables, plan revisions, lines and events identical; the first and last month
    identical; chain head hh_0007. With one event row deleted from the copy the drill fails, as it should.
  Throwaway databases and network removed.
- 2026-12-03 21:06 UTC, Ben in the Luxhome project thread: "own phase". Backup hook 5 is its own phase
  straight after Wave 9 (next number, its own branch, version and review), not part of Wave 9.
- 2026-12-04 20:33 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  Wave 9, pushing `phase-08-household-readiness-checks` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-04 20:36 UTC: pull request #8 (https://github.com/Ben-LuxForge/securo/pull/8) opened into `Dev`.
- 2026-12-04 21:33 UTC, Ben in the Luxhome project thread: "merge 8". Pull request #8 merged into `Dev` at
  21:34 UTC as merge commit `bc8565ae7922acb03eb4547d1e7db7bde094cf99`. Wave 9 (phase 08, version 0.0.9)
  is done.
- 2026-12-04 21:35 to 22:13 UTC: phase 09 (backup hook 5) built on `phase-09-household-backup-hook`. Checks on
  Kemel, PostgreSQL 16 (pgvector), Python 3.14, run as a non-root user:
  - household suite: 223 passed (5 new backup round-trip tests);
  - ruff and ty: clean;
  - upstream backend, module off: 10169 passed, 2 failed (the known bank-sync baseline), 3 skipped;
  - upstream backend, module on: 10203 passed, the same 2 failed, 3 skipped (Securo's own backup tests
    pass with the hook live);
  - frontend: 2486 passed; eslint clean; the build succeeds.
  Throwaway database and network removed.
- 2026-12-05 15:07 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  phase 09, pushing `phase-09-household-backup-hook` and opening a pull request into `Dev`.
  Merging still needs his word.
- 2026-12-05 15:09 UTC: pull request #9 (https://github.com/Ben-LuxForge/securo/pull/9) opened into `Dev`.
- 2026-12-05 20:48 UTC, Ben in the Luxhome project thread: "merge 9". Pull request #9 merged into `Dev` at
  20:49 UTC as merge commit `c2872c22ee9aed8f8b52416435c2575434b65811`. Phase 09 (version 0.0.10) is done.
- 2026-12-05 21:40 UTC, Ben in the Luxhome project thread: "plan deploy". 22:03 UTC: "go deploy", approving
  the LuxRail dev deployment plan (steps 1 to 9: test build on Kemel, backup first, build from the fork,
  household settings, deploy, synthetic household and browser check, 24-hour soak, restore drill, phase 10
  record). 22:30 UTC: "auto on" (deploy on every merge to `Dev`).
- 2026-12-05 22:05 to 22:31 UTC, phase 10 (LuxRail dev deployment):
  - Kemel: backend image from `Dev` (`c2872c2`) migrated `135` and `hh_0007` on a throwaway Postgres 17,
    healthy, household routes 401 signed out. The frontend image needs BuildKit, which Kemel's Docker lacks;
    its Dockerfile is unchanged from upstream, so LuxRail built it.
  - Backup first: dump `securo-20261205T221104Z` (75 tables).
  - LuxRail commit `cmt_01m9448nxwwcpty49gjtsn6ebn`: `backend`, `celery-beat` and `frontend` build from
    `Ben-LuxForge/securo` `Dev`; `HOUSEHOLD_ENABLED=true`; household migrate pre-deploy and start checks.
    Deployed 22:16 UTC: all five services online, `135 (head)` and `hh_0007 (head)` in the start logs.
  - Synthetic household A and B in workspace `Household A+B`: November approved, transfers recorded,
    closed (carry-forward 0 each); December approved; money with no findings. A first seeding run went into
    the admin's `Personal` workspace by mistake; the module was switched off there.
  - Real-site browser check at 390 pixels (sign in, month, money, settings, commitments): 24 of 24 passed.
  - LuxRail commit `cmt_01m9458v1kgrpacyw30vf29ks0`: auto-deploy on, without a redeploy.
- 2026-12-06 00:28 UTC, Ben in the Luxhome project thread: "go delete personal rows. carry on. cut short".
  The soak was cut short after 2 h 12 m: every hourly check had health 200, all five services online, no
  restarts and no tracebacks, and the household month-opening job ran. The household rows in `Personal`
  were deleted in one transaction (2 participants, 5 commitments, 3 plan revisions, 2 settlements,
  23 events and the rest; `Household A+B` untouched). Each of the five services was restarted through the
  LuxRail API and was back online in about 15 s, with the household data, the worker and beat intact.
- 2026-12-06 00:34 UTC, restore drill: the dump job and the Kemel restore test now also record an id
  fingerprint of each household table and the household chain head (installed on both hosts; the previous
  scripts kept as `.pre-household`). Dump `securo-20261206T003407Z` restored on Kemel into a throwaway
  Postgres 17: 75 row counts, 27 household fingerprints and head `hh_0007` matched; the integrity checks
  found nothing; both months recalculated and added up. Drill material removed from Kemel.
- Found during the drill: the Astraea pull (`securo-backup-pull`) has failed every night since
  2026-12-03, because it still points at Dreadnaught's old address (`10.10.180.0`; now `10.10.129.0`).
  The last snapshot in the IrHalak store is from 2026-12-02. Not changed yet: asked Ben.
- 2026-12-06 15:41 UTC, Ben in the Luxhome project thread: "fix pull". This approves pointing the Astraea
  pull at `10.10.129.0`, pinning Dreadnaught's new host key, the same change in
  `ops/backup/astraea/securo-backup-pull.sh`, and one manual pull and restore test. Done 19:42 to 19:45 UTC:
  - Astraea: `SRC` now `securo-pull@10.10.129.0:`; `/etc/securo-pull/known_hosts` pins only
    `SHA256:phqtfF7bmkQNwcO6sHWsD5wK5XBDaLAeExqbCi792yY` (read on the VM). Previous files kept as
    `.bak-20261206T194201Z`. Timer unchanged.
  - Manual pull: success; 6 new `securo` snapshots in the IrHalak store (dumps from 2026-12-03 to
    2026-12-06 02:15, newest `16d691ba`), 8 in all.
  - Kemel restore test, run by hand: PASS on `16d691ba` (row counts and household fingerprints match).
  - Noticed, not changed: Kemel's systemd says the `securo-restore-test` unit changed on disk without a
    daemon-reload.
- 2026-12-06 19:46 UTC, Ben in the Luxhome project thread: "yes commit". This approves committing
  phase 10, pushing `phase-10-luxrail-dev-deployment` and opening a pull request into `Dev`.
  Merging still needs his word.
