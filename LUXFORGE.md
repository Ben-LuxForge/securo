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
