"""Debt and interest (proposal section 7). Pure: no database, clock or network.

There is no single UK card method (7.1, 7.2), so the method is a setting per
debt and every forecast figure carries an "Estimate" label naming it (7.5).
Actual interest only ever comes from the lender (a statement or a Securo
transaction) and is labelled "Charged"; this module never produces it.

Rates are annual percentages as Decimal strings ("24.9"), never floats. Sums
are exact (Decimal at 50 digits for the fractional powers) and rounded half up
to the penny, once per statement or once per day, as the terms say.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Optional, Sequence

ACCRUALS = ("daily_365", "daily_actual", "daily_working", "daily_effective", "monthly_effective", "monthly_nominal")
POSTINGS = ("statement", "daily")
BALANCE_BASES = ("end_of_day", "average_daily")
ROUNDINGS = ("statement", "daily")
BUCKETS = ("purchase", "balance_transfer", "cash", "promo")
MIN_RULES = ("percent", "interest_fees_percent", "highest_of", "interest_fees_annual_share")

LABELS = {
    "daily_365": "daily, 365 days",
    "daily_actual": "daily, actual days in the year",
    "daily_working": "daily, working days only",
    "daily_effective": "daily, from an effective annual rate",
    "monthly_effective": "monthly, effective rate",
    "monthly_nominal": "monthly, rate / 12",
}

HUNDRED = Decimal(100)
CALIBRATION_PENCE, CALIBRATION_SHARE = 100, Decimal("0.02")  # 7.4: more than £1 or 2%


class DebtError(ValueError):
    """Terms the engine cannot work with."""


def pence(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rate(text: str) -> Decimal:
    """An annual percentage from its text form; refuses anything that is not a plain number."""
    try:
        value = Decimal(text)
    except Exception:
        raise DebtError(f"not a rate: {text!r}") from None
    if not value.is_finite() or value < 0 or value > 1000:
        raise DebtError(f"rate out of range: {text!r}")
    return value


@dataclass(frozen=True)
class Bucket:
    """One balance type with its own rate (7.4). `statement` is the part that was
    on the last statement; `new` is spending since (paid after the statement part)."""

    kind: str
    statement: int
    rate: Decimal
    new: int = 0
    promo_end: Optional[date] = None
    post_promo_rate: Optional[Decimal] = None

    def rate_on(self, day: date) -> Decimal:
        if self.promo_end is not None and day > self.promo_end and self.post_promo_rate is not None:
            return self.post_promo_rate
        return self.rate

    @property
    def balance(self) -> int:
        return self.statement + self.new


@dataclass(frozen=True)
class MinimumRule:
    """The minimum payment formula read off the statement (7.4)."""

    kind: str = "interest_fees_percent"
    percent: Decimal = Decimal(1)        # % of the balance (or of the rest)
    floor: int = 500                     # pence
    percent_b: Decimal = Decimal(0)      # highest_of: the plain-percentage alternative


@dataclass(frozen=True)
class Terms:
    kind: str = "card"                   # card | loan
    accrual: str = "daily_365"
    posting: str = "statement"
    balance_basis: str = "end_of_day"
    rounding: str = "statement"
    minimum: MinimumRule = field(default_factory=MinimumRule)
    annual_fee: int = 0
    annual_fee_month: Optional[int] = None
    interest_free: bool = True           # purchases interest-free when the last statement was paid in full
    payment_day: int = 25                # days after the statement date that the payment lands
    loan_payment: Optional[int] = None   # the contractual monthly payment, when the agreement gives it

    def check(self) -> None:
        for value, allowed, what in ((self.accrual, ACCRUALS, "accrual"), (self.posting, POSTINGS, "posting"),
                                     (self.balance_basis, BALANCE_BASES, "balance basis"),
                                     (self.rounding, ROUNDINGS, "rounding"),
                                     (self.minimum.kind, MIN_RULES, "minimum payment rule")):
            if value not in allowed:
                raise DebtError(f"unknown {what}: {value!r}")
        if self.kind not in ("card", "loan"):
            raise DebtError(f"unknown debt kind: {self.kind!r}")

    @property
    def label(self) -> str:
        """7.5: every forecast figure says it is an estimate and how it was worked out."""
        parts = [LABELS[self.accrual]]
        if self.accrual.startswith("daily"):
            parts.append("at statement" if self.posting == "statement" else "added daily")
            if self.balance_basis == "average_daily":
                parts.append("average daily balance")
        return "Estimate: " + ", ".join(parts)


# --- interest for one cycle ----------------------------------------------------------------

def _year_days(day: date) -> int:
    return 366 if calendar.isleap(day.year) else 365


def _daily_rate(annual: Decimal, day: date, accrual: str) -> Decimal:
    r = annual / HUNDRED
    if accrual == "daily_365" or accrual == "daily_working":
        return r / 365
    if accrual == "daily_actual":
        return r / _year_days(day)
    if accrual == "daily_effective":
        return (1 + r) ** (Decimal(1) / 365) - 1
    raise DebtError(f"{accrual} is not a daily method")


def _monthly_rate(annual: Decimal, accrual: str) -> Decimal:
    r = annual / HUNDRED
    if accrual == "monthly_nominal":
        return r / 12
    if accrual == "monthly_effective":
        return (1 + r) ** (Decimal(1) / 12) - 1
    raise DebtError(f"{accrual} is not a monthly method")


def cycle_interest(bucket: Bucket, start: date, days: int, terms: Terms,
                   movements: Sequence[tuple[int, int]] = (), interest_free: bool = False) -> tuple[int, Decimal]:
    """Interest on one bucket for a cycle of `days` days starting the day after `start`
    (the previous statement date). `movements` are (day index 1..days, pence) changes
    to the balance on that day. Returns (pence charged, exact amount)."""
    if interest_free:
        return 0, Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 50
        changes: dict[int, int] = {}
        for day_no, amount in movements:
            changes[day_no] = changes.get(day_no, 0) + amount
        balance = Decimal(bucket.balance)
        if terms.accrual.startswith("monthly"):
            end_balances = []
            for d in range(1, days + 1):
                balance += changes.get(d, 0)
                end_balances.append(balance)
            # Monthly methods charge on the balance at the start of the cycle, as a loan agreement
            # does, or on the average daily balance when that basis is chosen.
            base = (sum(end_balances, Decimal(0)) / days) if terms.balance_basis == "average_daily" else Decimal(bucket.balance)
            exact = max(base, Decimal(0)) * _monthly_rate(bucket.rate_on(start + timedelta(days=days)), terms.accrual)
            return pence(exact), exact
        balances: list[tuple[date, Decimal]] = []
        for d in range(1, days + 1):
            balance += changes.get(d, 0)
            balances.append((start + timedelta(days=d), balance))
        if terms.balance_basis == "average_daily":
            mean = sum((b for _, b in balances), Decimal(0)) / days
            balances = [(day, mean) for day, _ in balances]
        total = Decimal(0)
        carried = Decimal(0)  # interest already added to the balance (daily posting)
        for day, bal in balances:
            if terms.accrual == "daily_working" and day.weekday() >= 5:
                continue
            today = max(bal + carried, Decimal(0)) * _daily_rate(bucket.rate_on(day), day, terms.accrual)
            if terms.rounding == "daily":
                today = Decimal(pence(today))
            total += today
            if terms.posting == "daily":
                carried += today
        return pence(total), total


# --- payments ---------------------------------------------------------------------------

def allocation_order(buckets: Sequence[Bucket], on: date) -> list[int]:
    """7.1 and CONC 6.7.4R: highest rate first, ties by earliest promo end, then as listed."""
    far = date.max
    return sorted(range(len(buckets)), key=lambda i: (-buckets[i].rate_on(on), buckets[i].promo_end or far, i))


def allocate(buckets: Sequence[Bucket], amount: int, on: date) -> tuple[list[Bucket], int]:
    """Apply a payment: statement balances first (highest rate first), then new spending.
    Returns the buckets after it and anything left over (an overpayment)."""
    out = list(buckets)
    order = allocation_order(out, on)
    left = amount
    for part in ("statement", "new"):
        for i in order:
            have = getattr(out[i], part)
            take = min(have, left) if have > 0 else 0
            if take:
                out[i] = replace(out[i], **{part: have - take})
                left -= take
    return out, left


def minimum_payment(rule: MinimumRule, balance: int, interest: int, fees: int = 0, annual_fee: int = 0) -> int:
    """The statement's minimum payment, never more than the balance (7.1 formulas)."""
    if balance <= 0:
        return 0
    pct = lambda base, p: pence(Decimal(max(base, 0)) * p / HUNDRED)  # noqa: E731
    if rule.kind == "percent":
        due = max(rule.floor, pct(balance, rule.percent))
    elif rule.kind == "interest_fees_percent":       # Santander: interest + fees + 1%, at least £5
        due = max(rule.floor, interest + fees + pct(balance, rule.percent))
    elif rule.kind == "highest_of":                    # Barclaycard: £5, x% of balance, or interest + fees + x% of the rest
        rest = balance - interest - fees
        due = max(rule.floor, pct(balance, rule.percent_b), interest + fees + pct(rest, rule.percent))
    elif rule.kind == "interest_fees_annual_share":    # Amex: £25, or interest + fees + 1/12 annual fee + 2% of the rest
        share = pence(Decimal(annual_fee) / 12)
        rest = balance - interest - fees - share
        due = max(rule.floor, interest + fees + share + pct(rest, rule.percent))
    else:
        raise DebtError(f"unknown minimum payment rule: {rule.kind!r}")
    return min(due, balance)


def loan_payment(principal: int, annual: Decimal, months: int, accrual: str = "monthly_effective") -> int:
    """Level monthly payment for an amortising loan (7.3), rounded to the penny."""
    if months <= 0:
        raise DebtError("a loan needs a term")
    with localcontext() as ctx:
        ctx.prec = 50
        r = _monthly_rate(annual, accrual if accrual.startswith("monthly") else "monthly_effective")
        if r == 0:
            return pence(Decimal(principal) / months)
        return pence(Decimal(principal) * r / (1 - (1 + r) ** -months))


# --- forecast ---------------------------------------------------------------------------

def add_month(day: date, months: int = 1) -> date:
    y, m = divmod(day.month - 1 + months, 12)
    year, month = day.year + y, m + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


@dataclass(frozen=True)
class Cycle:
    statement_date: date
    opening: int
    interest: int
    fees: int
    payment: int
    closing: int
    minimum: int
    by_bucket: dict[str, int]
    label: str


@dataclass(frozen=True)
class Forecast:
    label: str
    cycles: tuple[Cycle, ...]
    total_interest: int
    cleared_on: Optional[date]
    warnings: tuple[str, ...]


def forecast(buckets: Sequence[Bucket], terms: Terms, start: date, months: int = 120,
             payment: Optional[int] = None) -> Forecast:
    """Month by month from the statement dated `start`, with no new spending.

    `payment` is a fixed monthly payment; None pays the minimum (cards) or the
    contractual payment (loans). A payment below the minimum is raised to it,
    and a payment that does not cover the interest is reported as never clearing.
    Nothing here is stored: the result is an estimate, labelled with its method."""
    terms.check()
    state = [replace(b, statement=b.balance, new=0) for b in buckets]
    cycles: list[Cycle] = []
    warnings: list[str] = []
    total_interest = 0
    cleared: Optional[date] = None
    previous_paid_in_full = False
    last_interest, statement_balance = 0, sum(b.balance for b in state)
    if terms.kind == "loan" and payment is None:
        payment = terms.loan_payment
        if payment is None:
            raise DebtError("a loan forecast needs the contractual payment or a payment to try")
    day = start
    for _ in range(months):
        if statement_balance <= 0:
            cleared = cleared or day
            break
        nxt = add_month(day)
        days = (nxt - day).days
        due = minimum_payment(terms.minimum, statement_balance, last_interest) if terms.kind == "card" else 0
        pay = due if payment is None else max(payment, due)
        if payment is not None and payment < due and "BELOW_MINIMUM" not in warnings:
            warnings.append("BELOW_MINIMUM")
        wanted = pay
        pay = min(pay, statement_balance)
        pay_on = max(1, min(terms.payment_day, days))
        paid_state, _ = allocate(state, pay, day + timedelta(days=pay_on))
        interest_by: dict[str, int] = {}
        new_state = []
        for before, after in zip(state, paid_state):
            moves = [(pay_on, after.balance - before.balance)] if after.balance != before.balance else []
            free = (terms.kind == "card" and terms.interest_free and previous_paid_in_full
                    and before.kind == "purchase")
            charged, _ = cycle_interest(before, day, days, terms, moves, interest_free=free)
            interest_by[before.kind] = interest_by.get(before.kind, 0) + charged
            new_state.append(replace(after, statement=after.balance + charged, new=0))
        interest = sum(interest_by.values())
        fees = terms.annual_fee if terms.annual_fee and terms.annual_fee_month == nxt.month else 0
        if fees:
            first = next((i for i, b in enumerate(new_state) if b.kind == "purchase"), 0)
            new_state[first] = replace(new_state[first], statement=new_state[first].statement + fees)
        closing = sum(b.balance for b in new_state)
        if closing > 0 and pay < wanted:
            # The final payment also clears that cycle's interest and any rounding, as a
            # lender's final instalment or statement would.
            pay += closing
            new_state = [replace(b, statement=0, new=0) for b in new_state]
            closing = 0
        previous_paid_in_full = pay >= statement_balance
        if pay <= interest and closing >= statement_balance and "NEVER_CLEARS" not in warnings:
            warnings.append("NEVER_CLEARS")
        cycles.append(Cycle(nxt, statement_balance, interest, fees, pay, closing, due, interest_by, terms.label))
        total_interest += interest
        state, statement_balance, last_interest, day = new_state, closing, interest, nxt
        if "NEVER_CLEARS" in warnings:
            break
    if cleared is None and statement_balance <= 0:
        cleared = day
    return Forecast(terms.label, tuple(cycles), total_interest, cleared, tuple(warnings))


# --- one real cycle ------------------------------------------------------------------------

def cycle_with_movements(buckets: Sequence[Bucket], start: date, days: int, terms: Terms,
                         movements: Sequence[tuple[int, int]], interest_free: bool = False
                         ) -> tuple[int, dict[str, int]]:
    """Interest for a cycle with real spending (+) and payments (-) on given days
    (1..days): spending goes to the purchase bucket's new part, payments are
    allocated as the lender would (`allocate`). Returns (total, per bucket)."""
    terms.check()
    state = [replace(b, statement=b.balance, new=0) for b in buckets]
    if not any(b.kind == "purchase" for b in state):
        state.append(Bucket("purchase", 0, state[0].rate if state else Decimal(0)))
    per: list[list[tuple[int, int]]] = [[] for _ in state]
    for day_no, amount in sorted(movements):
        before = [b.balance for b in state]
        if amount >= 0:
            i = next(i for i, b in enumerate(state) if b.kind == "purchase")
            state[i] = replace(state[i], new=state[i].new + amount)
        else:
            state, _ = allocate(state, -amount, start + timedelta(days=day_no))
        for i, b in enumerate(state):
            if b.balance != before[i]:
                per[i].append((day_no, b.balance - before[i]))
    original = [replace(b, statement=b.balance, new=0) for b in buckets]
    if len(original) < len(state):
        original.append(replace(state[-1], statement=0, new=0))
    by: dict[str, int] = {}
    for bucket, moves in zip(original, per):
        free = interest_free and terms.interest_free and bucket.kind == "purchase"
        charged, _ = cycle_interest(bucket, start, days, terms, moves, interest_free=free)
        by[bucket.kind] = by.get(bucket.kind, 0) + charged
    return sum(by.values()), by


# --- calibration --------------------------------------------------------------------------

@dataclass(frozen=True)
class Calibration:
    estimated: int
    charged: int
    difference: int
    check_settings: bool
    label: str


def calibrate(estimated: int, charged: int, label: str) -> Calibration:
    """7.4: compare the last cycle worked out with the current settings against what the
    lender charged. More than £1 or 2% out suggests checking the settings; nothing changes."""
    diff = estimated - charged
    big = abs(diff) > CALIBRATION_PENCE or (charged > 0 and Decimal(abs(diff)) > CALIBRATION_SHARE * charged)
    return Calibration(estimated, charged, diff, bool(big), label)
