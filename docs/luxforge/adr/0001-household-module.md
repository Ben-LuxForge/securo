# L0001. The household module and its own migration chain

- Status: Accepted (LuxForge fork)
- Date: 2026-11-30
- Scope: this fork only. LuxForge decisions are numbered L0001 onwards and kept
  in `docs/luxforge/adr/`, apart from upstream's `docs/adr/`, so upstream ADR
  numbers and their index never collide with ours.

## Context

LuxForge runs Securo for a household and needs household planning (participants,
ownership, contributions, pots, debts) on top of Securo's own ledger. Upstream
moves fast, so the fork must stay a close, mergeable copy: household code may
not spread through Securo's files, and Securo's own tests must not change.

## Decision

- **One package, off by default.** Backend code lives in `backend/app/household/`.
  `HOUSEHOLD_ENABLED` (default false) is the instance switch; off, nothing under
  `app/household` is imported or mounted. Per workspace the module is off until an
  owner or manager turns it on in the household settings (`hh_settings.enabled`).
- **Four small upstream hooks in this wave**, each marked `LuxForge fork, household
  hook N` in the file:
  1. `app/main.py` mounts the household router and middleware when enabled.
  2. `app/services/module_service.py` adds `ModuleId.HOUSEHOLD` and a provider that
     removes it unless the instance is on and the workspace opted in.
  3. `app/core/config.py` adds `household_enabled`.
  7. `docker-compose.yml` runs `python -m app.household.migrate` for the migrate job
     and the start-up check.
- **Catalog entry and "off by default".** Securo's test
  `test_invoices_is_the_only_module_off_by_default` pins the set of catalog modules
  that are off by default, and `MODULE_DEPLOYMENT_FLAGS` must stay empty. So the
  household catalog entry says `default_enabled=True`, and `HouseholdModuleProvider`
  removes it unless both switches are on. The effective default is still off
  everywhere, and no upstream test changes.
- **Per-request opt-in.** Securo's module resolver is synchronous and has no session.
  `HouseholdModuleMiddleware` reads the enabled workspaces once per API request,
  through the definer function `hh_enabled_workspaces()`, into a request-scoped
  context variable that the provider reads. There is no global cache. On any failure
  the answer is "nobody has it".
- **Own metadata, own chain.** hh_ tables sit on `HouseholdBase.metadata`, not
  Securo's `Base.metadata`, so Securo's drift and workspace-boundary tests see only
  Securo's tables. The chain is `backend/household_migrations/` with version table
  `hh_alembic_version` and revisions `hh_0001` onwards in one straight line. Each
  migration names the Securo revision it needs (`requires_securo`), and the chain's
  `env.py` refuses to run on an older Securo schema. Foreign keys to Securo tables
  are declared against Securo's Column objects, so the two metadata objects resolve
  them without being merged.
- **Workspace isolation in the database.** Every hh_ table has
  UNIQUE (workspace_id, id). References between hh_ tables are composite foreign
  keys on (workspace_id, x_id). References to Securo rows (users through workspace
  membership, group members, accounts) are plain foreign keys plus the constraint
  trigger `hh_check_workspace()`, a definer function. It runs on insert and update and
  raises `HH_WORKSPACE_MISMATCH`. Securo's tables get no index or trigger. hh_ rows
  can never change workspace. Delete rules never block a Securo delete:
  - a workspace delete cascades;
  - an account delete cascades ownership;
  - user and group-member links are set null;
  - what such a delete took away is written to `hh_event` by a trigger.
- **Audit and concurrency.** `hh_event` is append-only (a trigger rejects UPDATE).
  Every API write records an event with before and after values in the same
  transaction. Writes accept `Idempotency-Key`: the same key and body replays the
  stored answer, the same key with another body is 409 `HH_IDEMPOTENCY_CONFLICT`,
  and a race meets at the unique key. Mutable rows carry `row_version`; a stale one
  is 409 `HH_STALE` with the current row.
- **Row security as in Securo ADR 0043.** The migration enables row security on every
  hh_ table, with a policy on `app.workspace_id` for every role that does not own
  the tables. An install that connects as the owner is unaffected.
  `python -m app.household.cli apply-row-security <role>` grants the restricted role
  the household tables.
- **API outside Securo's contract baseline.** Routes are mounted with
  `include_in_schema=False`, so Securo's OpenAPI contract sweep is unchanged with the
  module on. The household routes have their own tests.

## Consequences

- Deploy order is always: Securo migrations, household migrations, application
  start. `python -m app.household.migrate upgrade` and `check-heads` do this. Off,
  they do exactly what Securo's commands do.
- Turning the module off keeps every household row.
- Upstream renames of a referenced column fail the household drift test on the
  upstream-tracking branch before they reach `Dev`.
- With the module on, every API request costs one small database query.

## Enforced by

`backend/household_tests/`, run with HOUSEHOLD_TEST_URL on PostgreSQL 16 with pgvector:
- chain checks: `scripts/check_household_migration_chain.py`;
- metadata and cross-metadata foreign keys;
- the household drift test;
- schema rules: unique key, row security, composite foreign key or trigger for
  every reference;
- a cross-workspace refusal for every reference type, on insert and update;
- Securo deletes are never blocked;
- the append-only event table;
- the migrate order guard;
- row security under a restricted role;
- the HTTP API, including idempotency replay, conflict and race, and stale
  `row_version`.

Securo's own suite runs unchanged with the module off and on.
