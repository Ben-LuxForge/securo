"""The pot ledger and the household's money states (proposal section 5).

Pure functions over plain values in integer pence: no database, clock or
network. Every pot figure is a sum over its entries, never a stored balance.

Entry kinds and what they move (A allocated, S settled spend, C committed):

| kind             | A   | S   | C   | meaning                                                      |
|------------------|-----|-----|-----|--------------------------------------------------------------|
| allocation       | +x  |     |     | money put into the pot                                       |
| release          | -x  |     |     | money taken back out to unallocated cash                     |
| transfer_in      | +x  |     |     | from another pot (paired with that pot's transfer_out)       |
| transfer_out     | -x  |     |     | to another pot                                               |
| debit_spend      |     | +x  |     | a debit or cash purchase paid from the pot                   |
| card_spend       |     |     | +x  | a card purchase from the pot, not yet repaid                 |
| card_repaid      |     | +x  | -x  | the part of a card repayment that settles pot spending        |
| refund           |     |     | -x  | money back on a pot purchase (can leave C below 0: a credit)   |
| credit_consumed  |     | -x  | +x  | a later, smaller repayment used up that credit                 |

A reversal is an entry of the same kind with the opposite sign (entries are
append-only). Available = A - S - C. Cash backing = A - S.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

MOVES: dict[str, tuple[int, int, int]] = {
    "allocation": (1, 0, 0),
    "release": (-1, 0, 0),
    "transfer_in": (1, 0, 0),
    "transfer_out": (-1, 0, 0),
    "debit_spend": (0, 1, 0),
    "card_spend": (0, 0, 1),
    "card_repaid": (0, 1, -1),
    "refund": (0, 0, -1),
    "credit_consumed": (0, -1, 1),
}
KINDS = tuple(MOVES)
CARD_KINDS = ("card_spend", "card_repaid", "refund", "credit_consumed")


class LedgerError(ValueError):
    """An entry the ledger cannot accept."""


@dataclass(frozen=True)
class Entry:
    pot: str
    kind: str
    amount_pence: int  # signed: a reversal carries the opposite sign
    card: Optional[str] = None  # the card account, for card kinds
    transaction: Optional[str] = None


@dataclass
class PotState:
    allocated: int = 0
    settled: int = 0
    committed: int = 0
    by_card: dict[str, int] = field(default_factory=lambda: defaultdict(int))

    @property
    def available(self) -> int:
        return self.allocated - self.settled - self.committed

    @property
    def backing(self) -> int:
        return self.allocated - self.settled


def validate(entry: Entry) -> None:
    if entry.kind not in MOVES:
        raise LedgerError(f"Unknown pot entry kind {entry.kind!r}.")
    if entry.amount_pence == 0:
        raise LedgerError("A pot entry moves a non-zero amount.")
    if entry.kind in CARD_KINDS and not entry.card:
        raise LedgerError(f"A {entry.kind} entry names the card it is on.")


def pot_states(entries: Iterable[Entry]) -> dict[str, PotState]:
    states: dict[str, PotState] = defaultdict(PotState)
    for entry in entries:
        validate(entry)
        a, s, c = MOVES[entry.kind]
        state = states[entry.pot]
        state.allocated += a * entry.amount_pence
        state.settled += s * entry.amount_pence
        state.committed += c * entry.amount_pence
        if c and entry.card:
            state.by_card[entry.card] += c * entry.amount_pence
    return dict(states)


# --- the household's money (5.1) and the checks (5.5) -----------------------------

@dataclass(frozen=True)
class Money:
    actual_cash: int            # real balances of the household's cash accounts
    card_liability: dict[str, int]  # owed on each card (positive = owed)
    reserved: int = 0           # approved pool commitments not yet paid (wave 6 fills this)


@dataclass(frozen=True)
class MoneyState:
    pots: dict[str, PotState]
    total_backing: int
    total_available: int
    total_committed: int
    unallocated: int
    findings: tuple[str, ...]


def money_state(entries: Sequence[Entry], money: Money) -> MoneyState:
    pots = pot_states(entries)
    backing = sum(p.backing for p in pots.values())
    available = sum(p.available for p in pots.values())
    committed = sum(p.committed for p in pots.values())
    unallocated = money.actual_cash - backing - money.reserved
    findings: list[str] = []
    if unallocated < 0:
        findings.append(f"CASH_OVERCOMMITTED: unallocated cash is {unallocated}")
    on_card: dict[str, int] = defaultdict(int)
    for pot in pots.values():
        for card, amount in pot.by_card.items():
            if amount > 0:
                on_card[card] += amount
    for card, amount in sorted(on_card.items()):
        if amount > money.card_liability.get(card, 0):
            findings.append(
                f"POT_COMMITTED_EXCEEDS_CARD: {card} has {amount} of pot spending but owes "
                f"{money.card_liability.get(card, 0)}"
            )
    return MoneyState(pots, backing, available, committed, unallocated, tuple(findings))


def claimed_total(amounts: Iterable[int]) -> int:
    """What entries claim of one transaction: reversals give their claim back."""
    return sum(amounts)


def check_claim(eligible_pence: int, already_claimed: int, new_claim: int) -> None:
    """A transaction cannot be claimed past its eligible amount (proposal 3.2)."""
    if already_claimed + new_claim > eligible_pence:
        raise LedgerError(
            f"HH_OVER_CLAIMED: this transaction has {eligible_pence - already_claimed} left to claim, "
            f"not {new_claim}."
        )
    if already_claimed + new_claim < 0:
        raise LedgerError("HH_OVER_CLAIMED: a reversal cannot give back more than was claimed.")
