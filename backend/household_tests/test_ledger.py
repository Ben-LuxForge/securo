"""Pot ledger and money states (pure): the section 5.3 and 5.4 scenarios step by
step, with every section 5.5 check after each step. Amounts in pence."""
from __future__ import annotations

import pytest

from app.household.ledger import Entry, LedgerError, Money, check_claim, money_state, pot_states

CAR = "pot-car"
GROC = "pot-groceries"
GIFT = "pot-gifts"
CARD = "card-a"


def check_all(entries, cash, card_owed, reserved=0):
    """Section 5.5 after a step; returns the state for the step's own asserts."""
    state = money_state(entries, Money(actual_cash=cash, card_liability={CARD: card_owed}, reserved=reserved))
    assert state.findings == (), state.findings
    assert state.unallocated >= 0                                   # cash identity
    assert cash == state.total_backing + reserved + state.unallocated
    on_card = sum(max(p.by_card.get(CARD, 0), 0) for p in state.pots.values())
    assert on_card <= card_owed                                     # card identity
    # Net worth: cash - card == available + unallocated + reserved - card balance not from pots.
    not_from_pots = card_owed - sum(p.by_card.get(CARD, 0) for p in state.pots.values())
    assert cash - card_owed == state.total_available + state.unallocated + reserved - not_from_pots
    return state


def test_bens_example_5_3():
    """£1,000 current account, £300 pot, £100 card purchase from the pot, then repaid."""
    e = [Entry(CAR, "allocation", 30000)]
    s = check_all(e, cash=100000, card_owed=0)
    car = s.pots[CAR]
    assert (car.available, car.committed, car.settled, car.backing, s.unallocated) == (30000, 0, 0, 30000, 70000)

    e.append(Entry(CAR, "card_spend", 10000, card=CARD))
    s = check_all(e, cash=100000, card_owed=10000)
    car = s.pots[CAR]
    assert (car.available, car.committed, car.settled, car.backing, s.unallocated) == (20000, 10000, 0, 30000, 70000)

    e.append(Entry(CAR, "card_repaid", 10000, card=CARD))
    s = check_all(e, cash=90000, card_owed=0)
    car = s.pots[CAR]
    assert (car.available, car.committed, car.settled, car.backing, s.unallocated) == (20000, 0, 10000, 20000, 70000)
    # Unallocated never moved: the purchase was always the pot's money.


def test_mixed_payment_5_4():
    """Card owes £250: £100 from the pot, £150 household spending. Paid in full."""
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "card_spend", 10000, card=CARD)]
    check_all(e, cash=100000, card_owed=25000)
    e.append(Entry(CAR, "card_repaid", 10000, card=CARD))  # the £150 settles the debt commitment (wave 6)
    s = check_all(e, cash=75000, card_owed=0)
    assert s.pots[CAR].backing == 20000                     # 300 -> 200, funded from backing, not H


def test_partial_payment_5_4():
    """Same card, £120 paid: £100 settles the pot commitment, £20 part of the debt."""
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "card_spend", 10000, card=CARD),
         Entry(CAR, "card_repaid", 10000, card=CARD)]
    s = check_all(e, cash=88000, card_owed=13000)           # £130 of the debt commitment still owed
    assert s.pots[CAR].committed == 0 and s.pots[CAR].backing == 20000


def test_split_purchase_5_4_and_the_claim_limit():
    """£120 card purchase: £80 Groceries, £40 Gifts; a third claim is refused."""
    e = [Entry(GROC, "allocation", 20000), Entry(GIFT, "allocation", 10000),
         Entry(GROC, "card_spend", 8000, card=CARD, transaction="t1"),
         Entry(GIFT, "card_spend", 4000, card=CARD, transaction="t1")]
    s = check_all(e, cash=100000, card_owed=12000)
    assert (s.pots[GROC].available, s.pots[GIFT].available) == (12000, 6000)
    check_claim(12000, 8000, 4000)
    with pytest.raises(LedgerError, match="HH_OVER_CLAIMED"):
        check_claim(12000, 12000, 1)


def test_refund_after_repayment_5_4():
    """£30 refunded on a pot purchase already repaid: a credit on the card,
    consumed when the next (smaller) statement is paid."""
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "card_spend", 10000, card=CARD),
         Entry(CAR, "card_repaid", 10000, card=CARD)]
    check_all(e, cash=90000, card_owed=0)
    e.append(Entry(CAR, "refund", 3000, card=CARD))
    s = money_state(e, Money(actual_cash=90000, card_liability={CARD: -3000}))
    car = s.pots[CAR]
    assert (car.available, car.committed) == (23000, -3000)
    # A credit on the card is a negative liability; the card identity only counts positive pot spending.
    assert s.findings == ()
    # Next statement: £50 of household spending less the £30 credit = £20 paid. The credit is consumed.
    e.append(Entry(CAR, "credit_consumed", 3000, card=CARD))
    s = check_all(e, cash=88000, card_owed=0)
    car = s.pots[CAR]
    assert (car.committed, car.settled, car.backing, car.available) == (0, 7000, 23000, 23000)


def test_transfers_between_pots_and_releases_keep_cash_the_same():
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "transfer_out", 5000), Entry(GIFT, "transfer_in", 5000),
         Entry(CAR, "release", 5000)]
    s = check_all(e, cash=100000, card_owed=0)
    assert (s.pots[CAR].available, s.pots[GIFT].available, s.unallocated) == (20000, 5000, 75000)


def test_reversal_is_the_same_kind_with_the_opposite_sign():
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "debit_spend", 4000), Entry(CAR, "debit_spend", -4000)]
    assert pot_states(e)[CAR].available == 30000


def test_findings_when_cash_is_overcommitted_or_pot_spending_exceeds_the_card():
    e = [Entry(CAR, "allocation", 30000), Entry(CAR, "card_spend", 10000, card=CARD)]
    s = money_state(e, Money(actual_cash=20000, card_liability={CARD: 5000}))
    assert any(f.startswith("CASH_OVERCOMMITTED") for f in s.findings)
    assert any(f.startswith("POT_COMMITTED_EXCEEDS_CARD") for f in s.findings)


@pytest.mark.parametrize("entry, problem", [
    (Entry(CAR, "card_spend", 100), "names the card"),
    (Entry(CAR, "allocation", 0), "non-zero"),
    (Entry(CAR, "gift", 100), "Unknown"),
])
def test_bad_entries_are_refused(entry, problem):
    with pytest.raises(LedgerError, match=problem):
        pot_states([entry])


def test_a_reversal_cannot_give_back_more_than_was_claimed():
    with pytest.raises(LedgerError):
        check_claim(10000, 3000, -4000)


def test_the_ledger_module_has_no_database_clock_or_network():
    import ast
    import inspect

    from app.household import ledger

    tree = ast.parse(inspect.getsource(ledger))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "collections", "dataclasses", "typing"}
