# L0006. Debt and interest: method settings, labelled estimates, calibration

- Status: Accepted (LuxForge fork)
- Date: 2026-12-03
- Builds on: [L0001](0001-household-module.md)

## Context

UK lenders work out card interest in different ways (proposal 7.1 and 7.2):

- daily on calendar days or only on working days;
- added at the statement or daily;
- on the end-of-day balance or the average daily balance;
- from a nominal rate or from an effective one.

On one £700 card for one month the answers range from £11.94 to £14.53 (HH-I1). Loans quote an APR
that is not the agreement's rate (7.3). So no single formula is right, and anything the module
works out must say plainly that it is an estimate.

## Decision

- **The method is a setting per debt** (7.4), held in effective-dated, append-only terms
  (`hh_debt_terms_version`):
  - accrual (`daily_365`, `daily_actual`, `daily_working`, `daily_effective`,
    `monthly_effective`, `monthly_nominal`), posting, balance basis and rounding;
  - one contractual rate per balance type (purchase, balance transfer, cash, promo), with an
    optional promo end date and the rate after it;
  - the minimum payment rule, from four kinds taken from the 7.1 lender terms:
    - `percent`;
    - `interest_fees_percent` (Santander);
    - `highest_of` (Barclaycard);
    - `interest_fees_annual_share` (Amex);
  - the annual fee and its month, the interest-free rule, the payment day, and for a loan its
    payment or term.
- **The rules are pure** (`app/household/debt.py`). There is no database, clock or network;
  amounts are Decimal at 50 digits and rounded half up to the penny.
  - Payments go to the highest rate first, then the earliest promo end, statement balances before
    new spending (CONC 6.7.4R as the lenders describe it).
  - A promo rate ends on its date, day by day.
  - Daily methods use each day's balance. Monthly methods charge on the balance at the start of the
    cycle, as a loan agreement does, or on the average daily balance when that basis is chosen.
  - With interest added at the statement, the end-of-day and average-daily bases give the same
    result. They differ only when interest is added daily.
  - A loan's payment comes from the agreement. Failing that, it is worked out from the term with
    the method set (7.3: £10,000 over 36 months at 6.9% is £308.31 with rate / 12 and £307.36 with
    the effective monthly rate). The final payment also clears that month's interest and rounding.
- **Tables (hh_0007).**
  - `hh_debt`: a card or loan, optionally linked to its Securo account (workspace trigger;
    `SET NULL` audited).
  - `hh_debt_terms_version`: append-only.
  - `hh_debt_bucket`: opening balances by type, from a statement. Only `archived_at` and
    `row_version` can change (8.4); new figures come with a new statement.
  - `hh_debt_statement`: what the lender charged. Append-only; the highest revision for a date
    wins, and `clear` removes it.
- **Forecasts are never actual** (7.5).
  - `GET /api/household/debts/{id}/forecast` works the figures out on read, from the latest
    statement or opening balances, and stores nothing. In particular, nothing is written as a
    Securo transaction.
  - Every cycle and total carries a label such as "Estimate: daily, 365 days, at statement".
  - The statements are returned beside the forecast, labelled "Charged", and are never added to
    it.
  - It warns `BELOW_MINIMUM` when the payment tried is under the minimum (and pays the minimum),
    and `NEVER_CLEARS` when the payment does not cover the interest.
- **Calibration (7.4).** Recording a statement works out the last cycle with the current terms:
  - from the previous statement's balances;
  - with real spending and payments on the linked Securo account, leaving out the interest
    transaction itself;
  - interest-free if the previous statement was paid in full by its due date.
  It compares the result with what the lender charged. If the difference is more than £1 or 2% of
  the charge, it says to check the settings. It never changes them.
- **API.**
  - `GET /api/household/debts` and `POST /api/household/debts`;
  - `GET /api/household/debts/{id}` and `PATCH /api/household/debts/{id}` (labels only);
  - `POST .../terms` and `POST .../statements`;
  - `GET .../forecast`.
  Every write goes through the write gate, accepts an `Idempotency-Key` and records an `hh_event`.

## Consequences

- Residual interest after the first month not paid in full is not modelled. Neither are late,
  cash and balance-transfer fees in forecasts. The annual fee is added to the purchase balance in
  its month, and so bears interest from then. `fees_bear_interest` is stored with the terms but not
  yet used.
- Working days are Monday to Friday; bank holidays are not known to the module.
- A debt payment commitment in the planner is not yet tied to the debt's forecast. The dashboard
  (Wave 8) shows them together.
- The FCA rules on minimum repayments and persistent debt could not be checked (7.1). The
  minimum payment rules are the lenders' published formulas, entered by the user from their own
  statement.

## Enforced by

`backend/household_tests/test_debt.py`:
- HH-I1 to the penny for every method, and the £2.59 spread;
- working days, daily rounding, daily posting, average balance, interest-free;
- promo expiry, allocation order (including after a promo ends) and every minimum payment rule
  from 7.1;
- loan payments on both rates;
- forecasts: labels, clearing, warnings, promo expiry, and loans paying off on their term;
- real spending and payments in a cycle;
- the calibration limits;
- no imports from the database, the clock or the network.

`backend/household_tests/test_debts_postgres.py`:
- forecasts labelled, repeatable and never stored as transactions;
- statements calibrating against the terms, including spending on the linked card;
- terms not changed by calibration;
- balance types from a statement;
- a loan from its term;
- workspace isolation, row versions and the append-only rules.
