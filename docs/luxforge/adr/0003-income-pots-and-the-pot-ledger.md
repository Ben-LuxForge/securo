# L0003. Income, payroll deductions, pots and the pot ledger

- Status: Accepted (LuxForge fork)
- Date: 2026-12-01
- Builds on: [L0001](0001-household-module.md), [L0002](0002-periods-and-commitments.md)

## Context

The contribution engine (Wave 5) needs each person's take-home pay, payroll deductions that pay a
commitment, and the household's pots. The pots must handle pot spending on a credit card without
counting it twice, both in what the household spends and in what it has to fund (proposal
section 5).

## Decision

- **Tables (hh_0003, hh_0004).**
  - `hh_income_source`: a participant's wage or other income. `included` marks it as part of
    the basis. It may name the account the money arrives in.
  - `hh_income_version`: effective-dated expected take-home pay. Append-only.
  - `hh_income_actual`: what arrived in a month, and the payroll deduction actually taken. It
    may link the credit transaction. Append-only; the highest revision wins, and `clear`
    undoes.
  - `hh_deduction_version`: an effective-dated payroll deduction that pays a commitment.
    Append-only.
  - `hh_pot` and `hh_pot_target_version`: a virtual pot (spending, savings or sinking), an
    optional linked account, and an effective-dated target and monthly allocation.
  - `hh_pot_entry`: the pot ledger. Append-only.
  - `hh_txn_claim`: one lock row per claimed Securo transaction.
  - `hh_commitment_version.funding_pot_id`: a pot-funded commitment, added in hh_0004 once
    pots exist. `funding` is now one of `pool`, `direct` or `pot`.
- **The ledger is pure** (`app/household/ledger.py`: no database, clock or network). The pot
  figures are sums of its entries, never stored balances:
  - Available = Allocated − Settled − Committed.
  - Cash backing = Allocated − Settled.
- **Entry kinds:** `allocation`, `release`, `transfer_in`, `transfer_out`, `debit_spend`,
  `card_spend`, `card_repaid`, `refund` and `credit_consumed`. A card purchase from a pot is
  Committed until the part of a repayment that settles it moves it to Settled. That part is
  funded from the pot's backing, never from the household requirement. A refund after
  repayment leaves Committed below zero, a credit on the card, which `credit_consumed` uses up
  when a smaller statement is paid.
- **Corrections are reversals.** A reversal is an entry of the same kind with the opposite
  sign, pointing at the original. A reversal can't itself be reversed, and each entry can be
  reversed once.
- **Claims (proposal 3.2).**
  - An entry that names a Securo transaction claims part of it. Claims are made under
    `SELECT ... FOR UPDATE` on that transaction's `hh_txn_claim` row, so simultaneous requests
    queue up. The total can never exceed the transaction's amount, and a reversal gives its
    claim back.
  - A deferred trigger repeats the check at commit.
  - `credit_consumed` moves no money, so it claims nothing.
- **Securo deletes are never blocked.**
  - A deleted transaction takes its pot entries and claim row with it (cascade), and the loss
    is written to `hh_event`.
  - A deleted account or transaction clears the link on income sources, actuals, pots and card
    entries (set null), audited by `hh_audit_link_lost()`.
  - Entries pointing at a removed entry are reversed with it (cascade) or lose the link
    (`ON DELETE SET NULL (related_entry_id)`, PostgreSQL 15 or later).
- **Money state (5.1, 5.5).** `GET /api/household/money` reports cash backing, unallocated cash
  and the section 5.5 findings (`CASH_OVERCOMMITTED`, `POT_COMMITTED_EXCEEDS_CARD`):
  - household cash is the current Securo balance of accounts the household owns
    (`hh_ownership`) or links to a pot, other than cards and loans;
  - card liability is what each household card owes;
  - "Reserved" is 0 until the planner (Wave 6) supplies it. Done in Wave 6: see L0005.
- **No pot user interface yet.** The proposal allows the pot screens to follow the
  functionality; they come with the dashboard work (Wave 8).

## Consequences

- An income actual linked to a transaction is not a claim: one credit cannot be shared between
  pots and income anyway, and the planner will reconcile income in Wave 6.
- There is no cached pot balance yet. Figures are summed from the ledger on read; the cache and
  its nightly check come with the integrity job (Wave 9).
- `included` on an income source is a label (proposal 8.4), not effective-dated. If it needs to
  change mid-year, that becomes a version in a later wave.

## Enforced by

`backend/household_tests/test_ledger.py`:
- sections 5.3 and 5.4 step by step, with every 5.5 check after each step;
- the ledger module has no database, clock or network.

`backend/household_tests/test_money_postgres.py`:
- income, deductions and the payroll variance;
- Ben's example over the API with real Securo transactions;
- split purchases, and ten parallel claims on one £100 purchase (exactly three £30 claims
  succeed);
- the database backstop;
- reversals giving claims back;
- transfers, and a refund after repayment;
- pot-funded commitments;
- no UPDATE on ledger rows;
- a Securo transaction delete removing its entry, recorded in `hh_event`.

The schema, drift, chain and isolation tests cover the new tables.
