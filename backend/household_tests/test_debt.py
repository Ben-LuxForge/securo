"""Debt and interest rules (pure): the proposal's HH-I1 table for every method,
promo expiry, allocation order and minimum payments built from the section 7.1
terms, loans (7.3), forecasts and calibration. Synthetic round figures."""
from __future__ import annotations

import ast
import inspect
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.household import debt
from app.household.debt import Bucket, MinimumRule, Terms, cycle_interest

CARD = Bucket("purchase", 70000, Decimal("24.9"))  # HH-I1: £700 at 24.9%
JAN = date(2025, 1, 1)                               # a non-leap year


def _hh_i1(accrual: str, start: date = JAN) -> int:
    return cycle_interest(CARD, start, 28, Terms(accrual=accrual))[0]


def test_hh_i1_every_method_to_the_penny():
    assert _hh_i1("daily_365") == 1337                     # £13.37
    assert _hh_i1("daily_actual", date(2024, 1, 1)) == 1333  # £13.33 in a leap year
    assert _hh_i1("daily_actual") == 1337                  # and the same as /365 otherwise
    assert _hh_i1("daily_effective") == 1194               # £11.94
    assert _hh_i1("monthly_effective") == 1309             # £13.09
    assert _hh_i1("monthly_nominal") == 1453               # £14.53
    # The spread on one month for one card, as the proposal says: £2.59.
    assert _hh_i1("monthly_nominal") - _hh_i1("daily_effective") == 259


def test_working_days_rounding_posting_and_average_balance():
    assert _hh_i1("daily_working") == debt.pence(Decimal(70000) * Decimal("0.249") / 365 * 20)  # 20 weekdays
    per_day = cycle_interest(CARD, JAN, 28, Terms(rounding="daily"))[0]
    assert per_day == 48 * 28 and per_day != 1337         # 47.75p rounded each day
    daily_post = cycle_interest(CARD, JAN, 28, Terms(posting="daily"))[1]
    assert daily_post > cycle_interest(CARD, JAN, 28, Terms())[1]  # interest on interest
    pay = [(10, -20000)]
    eod = cycle_interest(CARD, JAN, 28, Terms(), pay)[0]
    avg = cycle_interest(CARD, JAN, 28, Terms(balance_basis="average_daily"), pay)[0]
    assert eod == avg  # the same at statement posting: average x days = sum of daily balances
    assert cycle_interest(CARD, JAN, 28, Terms(), interest_free=True) == (0, Decimal(0))


def test_promo_rate_ends_on_its_date():
    promo = Bucket("promo", 70000, Decimal(0), promo_end=date(2025, 1, 15), post_promo_rate=Decimal("24.9"))
    charged, _ = cycle_interest(promo, JAN, 28, Terms())
    assert charged == debt.pence(Decimal(70000) * Decimal("0.249") / 365 * 14)  # 16 to 29 January
    assert promo.rate_on(date(2025, 1, 15)) == 0 and promo.rate_on(date(2025, 1, 16)) == Decimal("24.9")


def test_payments_go_to_the_highest_rate_first_then_earliest_promo_end():
    buckets = [
        Bucket("purchase", 10000, Decimal("24.9"), new=5000),
        Bucket("cash", 10000, Decimal("29.9")),
        Bucket("balance_transfer", 10000, Decimal(0), promo_end=date(2026, 6, 30), post_promo_rate=Decimal("24.9")),
        Bucket("promo", 10000, Decimal(0), promo_end=date(2026, 3, 31), post_promo_rate=Decimal("24.9")),
    ]
    assert debt.allocation_order(buckets, JAN) == [1, 0, 3, 2]
    after, left = debt.allocate(buckets, 25000, JAN)
    # Cash, then the purchase statement balance, then the earlier promo; new spending waits.
    assert [b.balance for b in after] == [5000, 0, 10000, 5000] and after[0].new == 5000 and left == 0
    after, left = debt.allocate(buckets, 50000, JAN)
    assert sum(b.balance for b in after) == 0 and left == 5000
    # After the promo ends the bucket moves up the order.
    # (24.9% now, level with purchases, and its promo end is the earlier one.)
    assert debt.allocation_order(buckets, date(2026, 4, 1)) == [1, 3, 0, 2]


def test_minimum_payment_rules_from_the_lenders_terms():
    santander = MinimumRule("interest_fees_percent", Decimal(1), 500)
    assert debt.minimum_payment(santander, 70000, 1337) == 2037          # interest + 1% of £700
    assert debt.minimum_payment(santander, 10000, 0) == 500              # at least £5
    assert debt.minimum_payment(santander, 300, 0) == 300                # never more than the balance
    barclaycard = MinimumRule("highest_of", Decimal(1), 500, percent_b=Decimal("2.5"))
    assert debt.minimum_payment(barclaycard, 70000, 1337) == 2024        # interest + 1% of the rest beats 2.5%
    assert debt.minimum_payment(barclaycard, 70000, 0) == 1750           # 2.5% of the balance
    amex = MinimumRule("interest_fees_annual_share", Decimal(2), 2500)
    assert debt.minimum_payment(amex, 70000, 1337, annual_fee=3000) == 1337 + 250 + 1368
    assert debt.minimum_payment(amex, 20000, 0) == 2500                  # at least £25
    assert debt.minimum_payment(MinimumRule("percent", Decimal(3), 500), 70000, 0) == 2100
    assert debt.minimum_payment(santander, 0, 0) == 0


def test_loan_payment_nominal_and_effective_7_3():
    assert debt.loan_payment(1000000, Decimal("6.9"), 36, "monthly_nominal") == 30831   # £308.31
    assert debt.loan_payment(1000000, Decimal("6.9"), 36, "monthly_effective") == 30736  # £307.36
    assert debt.loan_payment(36000, Decimal(0), 36) == 1000


def test_card_forecast_is_labelled_and_clears():
    f = debt.forecast([CARD], Terms(), JAN, payment=10000)
    assert f.label == "Estimate: daily, 365 days, at statement"
    assert all(c.label == f.label for c in f.cycles) and f.cleared_on is not None
    assert f.total_interest == sum(c.interest for c in f.cycles) > 0
    assert f.cycles[-1].closing == 0 and f.warnings == ()
    for before, after in zip(f.cycles, f.cycles[1:]):
        assert after.opening == before.closing


def test_forecast_warnings():
    low = debt.forecast([CARD], Terms(), JAN, months=3, payment=100)
    assert "BELOW_MINIMUM" in low.warnings and low.cycles[0].payment == low.cycles[0].minimum
    stuck = debt.forecast([CARD], Terms(minimum=MinimumRule("percent", Decimal(0), 100)), JAN, payment=100)
    assert "NEVER_CLEARS" in stuck.warnings and stuck.cleared_on is None


def test_forecast_promo_expiry_changes_the_interest():
    promo = Bucket("promo", 70000, Decimal(0), promo_end=date(2025, 3, 31), post_promo_rate=Decimal("24.9"))
    f = debt.forecast([promo], Terms(minimum=MinimumRule("percent", Decimal(1), 500)), JAN, months=6)
    interest = [c.interest for c in f.cycles]
    assert interest[:2] == [0, 0] and all(i > 0 for i in interest[3:])


def test_loan_forecast_pays_off_on_term():
    loan = Bucket("purchase", 1000000, Decimal("6.9"))
    terms = Terms(kind="loan", accrual="monthly_nominal", loan_payment=30831)
    f = debt.forecast([loan], terms, JAN, months=40)
    assert len(f.cycles) == 36 and f.cycles[-1].closing == 0  # the agreement's term
    assert f.label == "Estimate: monthly, rate / 12"
    with pytest.raises(debt.DebtError):
        debt.forecast([loan], Terms(kind="loan"), JAN)


def test_cycle_with_real_spending_and_payments():
    total, by = debt.cycle_with_movements([CARD], JAN, 28, Terms(), [(14, 10000)])
    exact = (Decimal(70000) * 28 + Decimal(10000) * 15) * Decimal("0.249") / 365
    assert total == debt.pence(exact) and by == {"purchase": total}
    paid, _ = debt.cycle_with_movements([CARD, Bucket("cash", 10000, Decimal("29.9"))], JAN, 28, Terms(),
                                        [(5, -10000)])
    unpaid, _ = debt.cycle_with_movements([CARD, Bucket("cash", 10000, Decimal("29.9"))], JAN, 28, Terms(), [])
    assert paid < unpaid


def test_calibration_suggests_but_never_changes():
    ok = debt.calibrate(1337, 1337, "Estimate: daily, 365 days, at statement")
    assert (ok.difference, ok.check_settings) == (0, False)
    near = debt.calibrate(1400, 1337, "x")      # 63p out, under £1 but over 2% of 1337 (26.7p)
    assert near.check_settings
    far = debt.calibrate(1453, 1194, "x")
    assert far.difference == 259 and far.check_settings
    big = debt.calibrate(100090, 100000, "x")   # 90p on £1,000: under both limits
    assert not big.check_settings


def test_bad_terms_are_refused():
    with pytest.raises(debt.DebtError):
        Terms(accrual="weekly").check()
    with pytest.raises(debt.DebtError):
        debt.rate("abc")
    with pytest.raises(debt.DebtError):
        debt.rate("-1")
    assert debt.add_month(date(2025, 1, 31)) == date(2025, 2, 28)
    assert date(2025, 1, 1) + timedelta(days=28) == date(2025, 1, 29)


def test_the_debt_rules_have_no_database_clock_network_or_randomness():
    tree = ast.parse(inspect.getsource(debt))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "calendar", "dataclasses", "datetime", "decimal", "typing"}
    assert "today(" not in inspect.getsource(debt)
