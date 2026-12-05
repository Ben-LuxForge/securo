# L0009. Household data in the in-app workspace backup (hook 5)

- Status: Accepted (LuxForge fork)
- Date: 2026-12-04
- Builds on: [L0001](0001-household-module.md), [L0008](0008-integrity-jobs-and-readiness.md)

## Context

Securo's in-app backup (`app/services/backup_service.py`) exports a workspace as one JSON file per
entity. It restores either over the current workspace (deleting its rows first, keeping ids) or
into a new workspace (every id new, every link rewritten through its id maps).

Until now it ignored the household tables. Securo's coverage check looks only at its own tables,
so this was consistent, but a restore was incomplete for a household. A restore over the current
workspace was also harmful: deleting and re-creating Securo's accounts and transactions cascaded
through the household's pot entries and settlements, or cleared its links. Ben decided on
2026-12-03 that this hook is its own phase, straight after Wave 9.

## Decision

- **One file.** The archive carries the household as `household.json`:
  - every household row of the workspace, table by table, in the order written;
  - its format number;
  - the household chain head.

  `metadata.json` gains a `household` count per table. Two tables are left out, each with its
  reason written into the file:
  - `hh_idempotency`: stored replies, kept for seven days;
  - `hh_txn_claim`: a cache, rebuilt on restore.

  A new household table must be listed in the order or among the left-out ones, or the export
  refuses to run, as Securo's own coverage check does.
- **Only when it can work.** The file is written only with `HOUSEHOLD_ENABLED`, and only when the
  archive holds the transactions the household points at (content "both" or "data"). With the
  module off, the archive is exactly upstream's.
- **Restoring over the current workspace.** The household's rows are deleted before Securo's, so
  none is cascaded or cleared halfway. After Securo's rows are back, the household's are
  inserted with their own ids.
- **Restoring into a new workspace.** Every household row gets a new id, and every reference is
  rewritten:
  - to other household rows, through the household's own map;
  - to accounts, transactions, recurring bills and group members, through Securo's id maps;
  - to users, kept only if they are members of the target workspace;
  - ids inside JSON (plan snapshots, event payloads, method shares), the same way.

  A reference to a Securo row the archive did not restore is cleared where it may be empty. Where
  it may not be, the row is left out, with a warning.
- **The claim lock rows** are rebuilt from the restored pot entries and settlements, so they always
  match.
- **Rows are inserted as recorded.** The restore does not go through the household services, so
  append-only rows come back exactly as they were. It records one `household.restored` event.
- **Warnings.**
  - An archive with household data restored where the module is off: the data is skipped and the
    restore says so.
  - An archive without household data restored over a workspace that has some: the restore says
    which links were lost.
- **The closed-month integrity check compares figures, not the hash.** The calculation hash
  includes record ids, which a restore into a new workspace changes. The check now compares the
  frozen calculation with a recalculation:
  - the method and shares;
  - the household requirement and its lines;
  - each person's inputs, responsibility and remaining;
  - the target and difference.

  Names are left out, so a rename is not a change.

## Consequences

- Upstream hook 5 adds 73 lines to `backup_service.py` and changes none: the export block, `_household_payload`,
  the clear before Securo's deletes, and the insert after its rows. Each is marked
  `LuxForge fork, household hook 5`. Check them first at every upstream merge, because the restore
  function changes often upstream.
- The whole-database nightly dump is still the disaster-recovery path (L0008). The in-app backup
  is the per-workspace copy a user can take and restore themselves.
- A restored month that was approved keeps its frozen plan. Its live figures are recalculated in
  the new workspace, so a draft month's calculation hash is new there, as it should be.

## Enforced by

`backend/household_tests/test_backup_postgres.py`:
- the archive carries the household, with counts in the metadata;
- restore into a new workspace:
  - every row is back, every id is new, and no row points into the original workspace;
  - the integrity checks find nothing;
  - the closed month reads the same, and the pots hold the same;
- restore over the current workspace: changes made after the backup are gone, everything else is
  back with the same ids, and it is clean;
- with the module off the archive is upstream's, and a household archive restored there says it
  was skipped;
- an old archive restored over household data says what links were lost.

Securo's own backup tests run unchanged, with the module off and on.
