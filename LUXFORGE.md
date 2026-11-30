# Securo at LuxForge

This repository is LuxForge's fork of [Securo](https://github.com/securo-finance/securo), the
open-source, self-hosted personal finance manager by the Securo authors. LuxForge runs it for a
household and plans to add an isolated Household module. It stays a close, upstream-compatible
fork: Securo's own code is changed as little as possible, and LuxForge additions live in their
own module.

The documentation in `README.md`, `CONTRIBUTING.md`, `AGENTS.md` and `docs/` applies unless this
file says otherwise.

## Licence

Securo's licence and copyright notices apply unchanged (see `LICENSE`).

## Branches

| Branch | Holds |
| --- | --- |
| `main` | The fork's copy of upstream `main`, under the operator's control. |
| `upstream-main` | Tracks upstream `securo-finance/securo` `main`. Only fast-forwarded from upstream; never committed to. |
| `Dev` | The LuxForge integration and deployment branch. It starts at the upstream release tag LuxForge runs (`v0.23.0`) and takes upstream releases by pull request. |
| `phase-XX-*` | One approved change each, merged into `Dev` by pull request. |

Upstream releases reach `Dev` by merging an upstream release tag, never upstream `main` directly,
so `Dev` always sits on a released upstream version plus LuxForge changes.

## Versions

LuxForge's version of this fork is in `VERSION` (SemVer, starting at `0.0.1`; each phase adds one
to PATCH). It is separate from Securo's own release number, which stays in the upstream files.

## Working rules

- LuxForge agent and contributor rules: Pillars
  [`standards/ai-agent-governance.md`](https://github.com/LuxForge-ltd/pillars/blob/main/standards/ai-agent-governance.md).
  The integration branch is `Dev`; the phase ledger is `PHASES.md`.
- Securo's own rules in `AGENTS.md` still apply to any code change (workspace boundary, write
  gates, exact money, numbered migrations, translations, tests).
- No GitHub Actions run for LuxForge work. Builds, tests and checks run on LuxForge devices
  (Pillars `standards/devices.md`). Upstream's workflow files are left in place so upstream
  merges stay clean.
- Dev and test deployments go to LuxRail (Pillars `standards/luxrail.md`), as the `securo`
  project, LAN only, with synthetic data.
- Credentials and infrastructure values stay out of the repository.

## The household module

LuxForge's household planning lives in its own package and is off unless switched on
(decision record: [`docs/luxforge/adr/0001-household-module.md`](docs/luxforge/adr/0001-household-module.md)).

| Where | What |
| --- | --- |
| `backend/app/household/` | Models, services, API (`/api/household`), migrate wrapper, row-security grants |
| `backend/household_migrations/`, `backend/household_alembic.ini` | The household migration chain (`hh_alembic_version`, `hh_0001` onwards) |
| `backend/household_tests/` | Household tests, outside Securo's `tests/` |
| `backend/scripts/check_household_migration_chain.py` | The chain checker |
| `docs/luxforge/adr/` | LuxForge decision records (L0001 onwards) |

Switches: `HOUSEHOLD_ENABLED` (instance, default `false`), then the workspace's own household
setting (owner or manager, default off).

Upstream files touched, each marked `LuxForge fork, household hook N`. Check these first when
merging an upstream release:

| Hook | File | Edit |
| --- | --- | --- |
| 1 | `backend/app/main.py` | Mount the household router and middleware when enabled |
| 2 | `backend/app/services/module_service.py` | `ModuleId.HOUSEHOLD`, its catalog entry and `HouseholdModuleProvider` |
| 3 | `backend/app/core/config.py` | `household_enabled` setting |
| 7 | `docker-compose.yml` | Migrate job and start-up check run `python -m app.household.migrate` |

Commands, from `backend/`:

```sh
python -m app.household.migrate upgrade       # Securo's chain, then the household chain (if enabled)
python -m app.household.migrate check-heads   # start-up check for both chains
python -m app.household.cli apply-row-security <role>   # after app.cli apply-row-security, when ROW_SECURITY_ENABLED
python scripts/check_household_migration_chain.py
HOUSEHOLD_TEST_URL=postgresql+asyncpg://... uv run pytest household_tests -p no:cacheprovider
```

On LuxRail, the pre-deploy command becomes `python -m app.household.migrate upgrade` and the
start command's schema check becomes `python -m app.household.migrate check-heads`. This needs
an image built from this fork: the published upstream images have no household code.
