"""Commitment timelines (pure): derived ranges, states, due dates, overrides.

The ten scripted sequences are the Wave 3 acceptance check "derived ranges
correct across 10 scripted version sequences".
"""
from __future__ import annotations

from datetime import date

import pytest

from app.household import schedule
from app.household.schedule import Override, ScheduleError, Terms

M = lambda y, m: date(y, m, 1)  # noqa: E731


def T(frm, kind="start", rev=1, amount=10000, freq="monthly", due=1, anchor=None, **kw) -> Terms:
    return Terms(effective_from=frm, revision=rev, kind=kind, amount_pence=amount, frequency=freq,
                 due_day=due, anchor_date=anchor or frm.replace(day=due or 1), **kw)


# Each case: versions (in any order), then expectations per month:
# (month, status, amount_pence, due days).
SEQUENCES = [
    ("1 single start",
     [T(M(2027, 1))],
     [(M(2026, 12), "not_started", 0, []), (M(2027, 1), "active", 10000, [1]), (M(2027, 6), "active", 10000, [1])]),
    ("2 price rise from March",
     [T(M(2027, 1)), T(M(2027, 3), "change", amount=12000)],
     [(M(2027, 2), "active", 10000, [1]), (M(2027, 3), "active", 12000, [1]), (M(2027, 9), "active", 12000, [1])]),
    ("3 correction to the same month: highest revision wins",
     [T(M(2027, 1)), T(M(2027, 3), "change", amount=12000), T(M(2027, 3), "change", rev=2, amount=11500)],
     [(M(2027, 3), "active", 11500, [1])]),
    ("4 pause then resume",
     [T(M(2027, 1)), T(M(2027, 4), "pause"), T(M(2027, 6), "resume")],
     [(M(2027, 3), "active", 10000, [1]), (M(2027, 4), "paused", 0, []), (M(2027, 5), "paused", 0, []),
      (M(2027, 6), "active", 10000, [1])]),
    ("5 cancel ends it",
     [T(M(2027, 1)), T(M(2027, 5), "cancel")],
     [(M(2027, 4), "active", 10000, [1]), (M(2027, 5), "ended", 0, []), (M(2028, 1), "ended", 0, [])]),
    ("6 due day 31 clamps in short months",
     [T(M(2027, 1), due=31, anchor=date(2027, 1, 31))],
     [(M(2027, 2), "active", 10000, [28]), (M(2027, 4), "active", 10000, [30]), (M(2027, 5), "active", 10000, [31])]),
    ("7 quarterly keeps its phase across a price change",
     [T(M(2027, 1), freq="quarterly", due=15, anchor=date(2027, 1, 15)),
      T(M(2027, 2), "change", amount=20000, freq="quarterly", due=15, anchor=date(2027, 1, 15))],
     [(M(2027, 1), "active", 10000, [15]), (M(2027, 2), "active", 0, []), (M(2027, 4), "active", 20000, [15]),
      (M(2027, 7), "active", 20000, [15])]),
    ("8 weekly counts its occurrences",
     [T(M(2027, 1), freq="weekly", due=None, anchor=date(2027, 1, 4))],
     [(M(2027, 1), "active", 40000, [4, 11, 18, 25]), (M(2027, 3), "active", 50000, [1, 8, 15, 22, 29])]),
    ("9 change the due day",
     [T(M(2027, 1), due=1), T(M(2027, 2), "change", due=20, anchor=date(2027, 2, 20))],
     [(M(2027, 1), "active", 10000, [1]), (M(2027, 2), "active", 10000, [20])]),
    ("10 paused, resumed with a new amount, then cancelled",
     [T(M(2027, 1)), T(M(2027, 2), "pause"), T(M(2027, 3), "resume", amount=9000),
      T(M(2027, 8), "cancel", amount=9000)],
     [(M(2027, 2), "paused", 0, []), (M(2027, 3), "active", 9000, [1]), (M(2027, 7), "active", 9000, [1]),
      (M(2027, 8), "ended", 0, [])]),
]


@pytest.mark.parametrize("name, versions, expected", SEQUENCES, ids=[s[0] for s in SEQUENCES])
def test_scripted_sequences(name, versions, expected):
    timeline = schedule.resolve(reversed(versions))
    schedule.validate(timeline)
    for month, state, amount, days in expected:
        plan = schedule.plan_month(timeline, month)
        assert plan.status == state, (name, month)
        assert plan.amount_pence == amount, (name, month)
        assert [d.day for d in plan.due_dates] == days, (name, month)


def test_ranges_are_derived_never_stored():
    timeline = schedule.resolve([T(M(2027, 1)), T(M(2027, 4), "change", amount=1), T(M(2027, 9), "cancel")])
    assert [(f, u) for f, u, _ in schedule.ranges(timeline)] == [
        (M(2027, 1), M(2027, 4)), (M(2027, 4), M(2027, 9)), (M(2027, 9), None)]


@pytest.mark.parametrize("versions, problem", [
    ([T(M(2027, 1), "change")], "must be a start"),
    ([T(M(2027, 1)), T(M(2027, 2))], "starts once"),
    ([T(M(2027, 1)), T(M(2027, 2), "cancel"), T(M(2027, 3), "change")], "cannot follow a cancel"),
    ([T(M(2027, 1)), T(M(2027, 2), "pause"), T(M(2027, 3), "change")], "cannot follow a pause"),
    ([T(M(2027, 1)), T(M(2027, 2), "resume")], "cannot follow a start"),
    ([T(M(2027, 1), responsibility="personal")], "names the participant"),
    ([T(M(2027, 1), funding="direct")], "names who pays"),
])
def test_impossible_timelines_are_refused(versions, problem):
    with pytest.raises(ScheduleError, match=problem):
        schedule.validate(schedule.resolve(versions))


def test_effective_from_must_be_a_month_start():
    with pytest.raises(ScheduleError):
        schedule.resolve([T(date(2027, 1, 2))])


def test_overrides_skip_change_and_clear():
    timeline = schedule.resolve([T(M(2027, 1))])
    month = M(2027, 2)
    assert schedule.plan_month(timeline, month, Override(1, "skip")).amount_pence == 0
    assert schedule.plan_month(timeline, month, Override(1, "amount", 7500)).amount_pence == 7500
    latest = schedule.latest_override([Override(1, "skip"), Override(2, "clear")])
    assert latest is None
    assert schedule.plan_month(timeline, month, latest).amount_pence == 10000


def test_anchor_keeps_quarterly_phase_and_needs_one_for_weekly():
    prev = T(M(2027, 1), freq="quarterly", due=15, anchor=date(2027, 1, 15))
    assert schedule.derive_anchor(prev, M(2027, 5), "quarterly", 20, None) == date(2027, 1, 20)
    assert schedule.derive_anchor(prev, M(2027, 5), "monthly", 20, None) == date(2027, 5, 20)
    with pytest.raises(ScheduleError):
        schedule.derive_anchor(prev, M(2027, 5), "weekly", None, None)


def test_the_schedule_module_has_no_database_clock_or_network():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(schedule))
    imported = {n.names[0].name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)} | {
        (n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert imported <= {"__future__", "calendar", "dataclasses", "datetime", "typing"}
    assert "today" not in inspect.getsource(schedule)
