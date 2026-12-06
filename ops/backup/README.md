# Securo nightly backup

These are the files running on LuxForge hosts for the Securo dev deployment on the Dreadnaught
LuxRail (project `securo`, environment `dev`). They contain no secrets: the token and the restic
credentials live in root-only files on each host, listed below. Times are UTC.

| When | Host | What | Files |
| --- | --- | --- | --- |
| Daily 02:15 | Dreadnaught | Dump the database to `/srv/spare/securo` (newest 14 kept) | `dreadnaught/` |
| Daily 03:30 | Astraea | Pull new dumps (read-only rsync key) and back them up to the IrHalak restic store, tag `securo`, host `dreadnaught` | `astraea/` |
| Sundays 04:20 | IrHalak, backup store CT 102 | Forget old `securo` snapshots: keep 14 daily, 8 weekly, 12 monthly | `irhalak/` |
| Sundays 04:30 | Kemel | Restore the newest snapshot into a throwaway Postgres 17 and compare every table's row count | `kemel/` |

How each piece works:

- **Dump.**
  - `luxrail connect` refuses environment tokens, because it lists every project first. So
    `securo-backup-dump` reads the database URL from LuxRail's local API
    (`127.0.0.1:5050`), using only routes inside the `securo`/`dev` environment. Each read is
    recorded in LuxRail's audit log.
  - It runs pinned `pgvector/pgvector:0.8.7-pg17-bookworm` on the environment's own Docker
    network.
  - Next to each dump it writes `.counts`, `.sha256` and, last, `.ready`.
  - The service runs as `securo-backup`, which is in the `docker` group. In practice that gives
    it root-level access on Dreadnaught.
- **Pull.** User `securo-pull` on Dreadnaught has one key, restricted to:
  `restrict,from="<Astraea>",command="/usr/bin/rrsync -ro /srv/spare/securo"`.
  - Astraea pins Dreadnaught's host key, checks each SHA-256 and skips dumps already in restic.
  - It uses pinned `restic/restic:0.17.3`.
- **Prune.** This is a separate job from LuxHome's prune (Sundays 04:00). LuxHome's rule groups
  snapshots by path, and Securo's paths carry a timestamp, so that rule would keep every Securo
  snapshot. This job touches only the `securo` tag. LuxHome's prune still runs the weekly
  `restic check`.
- **Restore test.** One line per run goes to `/var/log/securo-restore-test.log` (PASS or FAIL).
  The `.counts` file also holds an id fingerprint of each household table (`hh_x#ids=<md5>`) and
  the household chain head, so a restore is checked for the same household rows, not only the
  same number.

Secrets on the hosts, never in this repository:

| Host | File | Holds |
| --- | --- | --- |
| Dreadnaught | `/etc/securo-backup/luxrail-token` (root, 0600) | LuxRail environment token for `securo`/`dev` |
| Astraea | `/etc/securo-pull/{id_ed25519,known_hosts,restic.env,restic-password}` (root, 0600) | Pull key, Dreadnaught's host key, restic store login and repository password |
| Kemel | `/etc/securo-restore-test/{restic.env,restic-password}` (root, 0600) | Restic store login and repository password |
| CT 102 | `/etc/luxhome-restic-prune.{env,password}` | LuxHome's existing prune settings, reused |

Install: copy each `*.sh` to `/usr/local/sbin/<name without .sh>` (0755 root) and the units to
`/etc/systemd/system/`. Then run `systemctl daemon-reload`, start the service once by hand and
check it, and only then run `systemctl enable --now <name>.timer`. To roll back, disable the
four timers, and remove the `securo-pull` key and user from Dreadnaught.
