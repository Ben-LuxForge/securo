"""Commitment timelines: which terms apply in a month, and when it is due.

Pure functions over plain values: no database, clock or network.

Versions are append-only and have no end date (proposal 8.2). A version runs
from its `effective_from` month until the next version's; a correction to the
same start month is a new row with a higher `revision`, and the highest
revision wins. Pause, resume and cancel are version kinds, not flags.
Periods are calendar months (G8).
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Iterable, Optional, Sequence

KINDS = ("start", "change", "pause", "resume", "cancel")
FREQUENCIES = ("weekly", "biweekly", "monthly", "quarterly", "semiannual", "yearly")
MONTHLY_FAMILY = {"monthly": 1, "quarterly": 3, "semiannual": 6, "yearly": 12}


class ScheduleError(ValueError):
    """A version that cannot follow the timeline it would join."""


@dataclass(frozen=True)
class Terms:
    """One version row's terms (amounts in integer pence)."""

    effective_from: date
    revision: int
    kind: str
    amount_pence: int
    frequency: str
    due_day: Optional[int]
    anchor_date: date
    responsibility: str = "household"
    responsible_participant_id: Optional[str] = None
    funding: str = "pool"
    payer_participant_id: Optional[str] = None
    funding_pot_id: Optional[str] = None


@dataclass(frozen=True)
class Override:
    revision: int
    kind: str  # skip | amount | clear
    amount_pence: Optional[int] = None


@dataclass(frozen=True)
class MonthPlan:
    month: date
    status: str  # active | paused | ended | not_started
    terms: Optional[Terms]
    due_dates: tuple[date, ...]
    amount_pence: int
    overridden: bool = False


def month_start(day: date) -> date:
    return day.replace(day=1)


def add_months(month: date, months: int) -> date:
    index = month.year * 12 + month.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


def clamp_day(month: date, day: int) -> date:
    return month.replace(day=min(day, calendar.monthrange(month.year, month.month)[1]))


def resolve(versions: Iterable[Terms]) -> list[Terms]:
    """The timeline: one row per start month (highest revision), in order."""
    best: dict[date, Terms] = {}
    for version in versions:
        if version.effective_from.day != 1:
            raise ScheduleError("effective_from must be the first day of a month")
        current = best.get(version.effective_from)
        if current is None or version.revision > current.revision:
            best[version.effective_from] = version
    return [best[month] for month in sorted(best)]


def terms_at(timeline: Sequence[Terms], month: date) -> Optional[Terms]:
    """The version in force for `month`, or None before the first one."""
    found = None
    for version in timeline:
        if version.effective_from <= month:
            found = version
        else:
            break
    return found


def status_at(timeline: Sequence[Terms], month: date) -> str:
    version = terms_at(timeline, month)
    if version is None:
        return "not_started"
    if version.kind == "pause":
        return "paused"
    if version.kind == "cancel":
        return "ended"
    return "active"


def ranges(timeline: Sequence[Terms]) -> list[tuple[date, Optional[date], Terms]]:
    """Derived (from, until-exclusive, version) ranges; the last one is open."""
    out = []
    for index, version in enumerate(timeline):
        until = timeline[index + 1].effective_from if index + 1 < len(timeline) else None
        out.append((version.effective_from, until, version))
    return out


def due_dates(version: Terms, month: date) -> tuple[date, ...]:
    """Nominal due dates of `version` inside `month`."""
    next_month = add_months(month, 1)
    if version.frequency in MONTHLY_FAMILY:
        step = MONTHLY_FAMILY[version.frequency]
        anchor_month = month_start(version.anchor_date)
        gap = (month.year - anchor_month.year) * 12 + month.month - anchor_month.month
        if gap < 0 or gap % step:
            return ()
        day = version.due_day or version.anchor_date.day
        return (clamp_day(month, day),)
    step_days = 7 if version.frequency == "weekly" else 14
    current = version.anchor_date
    if current >= next_month:
        return ()
    if current < month:
        skips = (month - current).days // step_days
        current = current + timedelta(days=skips * step_days)
        while current < month:
            current += timedelta(days=step_days)
    out = []
    while current < next_month:
        out.append(current)
        current += timedelta(days=step_days)
    return tuple(out)


def plan_month(timeline: Sequence[Terms], month: date, override: Optional[Override] = None) -> MonthPlan:
    """What the commitment asks for in one month, after any override."""
    month = month_start(month)
    status = status_at(timeline, month)
    version = terms_at(timeline, month)
    if status != "active" or version is None:
        return MonthPlan(month, status, version, (), 0)
    dates = due_dates(version, month)
    amount = version.amount_pence * len(dates)
    if override is not None and override.kind == "skip":
        return MonthPlan(month, status, version, (), 0, overridden=True)
    if override is not None and override.kind == "amount" and override.amount_pence is not None:
        return MonthPlan(month, status, version, dates, override.amount_pence, overridden=True)
    return MonthPlan(month, status, version, dates, amount)


def latest_override(overrides: Iterable[Override]) -> Optional[Override]:
    rows = sorted(overrides, key=lambda o: o.revision)
    if not rows or rows[-1].kind == "clear":
        return None
    return rows[-1]


_ALLOWED_AFTER = {
    "start": {"change", "pause", "cancel"},
    "change": {"change", "pause", "cancel"},
    "resume": {"change", "pause", "cancel"},
    "pause": {"resume", "cancel"},
    "cancel": set(),
}


def validate(timeline: Sequence[Terms]) -> None:
    """A timeline is a start, then only moves its states allow; nothing follows a cancel."""
    if not timeline:
        return
    if timeline[0].kind != "start":
        raise ScheduleError("The first version of a commitment must be a start.")
    for previous, version in zip(timeline, timeline[1:]):
        if version.kind == "start":
            raise ScheduleError("A commitment starts once; later versions are changes.")
        if version.kind not in _ALLOWED_AFTER[previous.kind]:
            raise ScheduleError(f"A {version.kind} cannot follow a {previous.kind}.")
    for version in timeline:
        if version.amount_pence <= 0:
            raise ScheduleError("Amounts are positive pence.")
        if version.frequency not in FREQUENCIES:
            raise ScheduleError(f"Unknown frequency {version.frequency!r}.")
        if version.responsibility == "personal" and not version.responsible_participant_id:
            raise ScheduleError("A personal commitment names the participant responsible.")
        if version.funding == "direct" and not version.payer_participant_id:
            raise ScheduleError("A directly paid commitment names who pays it.")
        if (version.funding == "pot") != bool(version.funding_pot_id):
            raise ScheduleError("A pot-funded commitment names its pot, and only it does.")


def check_next(existing: Iterable[Terms], new: Terms) -> list[Terms]:
    """The timeline with `new` added, or ScheduleError if it would be invalid."""
    timeline = resolve([*existing, new])
    validate(timeline)
    return timeline


def next_revision(timeline_rows: Iterable[Terms], effective_from: date) -> int:
    return 1 + max((v.revision for v in timeline_rows if v.effective_from == effective_from), default=0)


def derive_anchor(previous: Optional[Terms], effective_from: date, frequency: str,
                  due_day: Optional[int], anchor: Optional[date]) -> date:
    """Where a new version's schedule is anchored.

    Monthly-family schedules keep the previous version's phase (so a quarterly
    bill stays in its quarter) and take the new due day; a frequency change
    starts the phase at `effective_from`. Weekly schedules keep the previous
    anchor unless a new one is given.
    """
    if anchor is not None:
        return anchor
    if frequency in MONTHLY_FAMILY:
        if previous is not None and previous.frequency == frequency:
            base = month_start(previous.anchor_date)
        else:
            base = effective_from
        return clamp_day(base, due_day or (previous.anchor_date.day if previous is not None else base.day))
    if previous is not None and previous.frequency == frequency:
        return previous.anchor_date
    raise ScheduleError("A weekly or biweekly schedule needs an anchor date.")


def with_kind(previous: Terms, kind: str, effective_from: date, revision: int) -> Terms:
    """Pause, resume and cancel copy the terms they interrupt."""
    return replace(previous, kind=kind, effective_from=effective_from, revision=revision)


def correction_kind(timeline: Sequence[Terms], effective_from: date, kind: str) -> str:
    """A change in the month a commitment starts corrects its start version."""
    if timeline and kind == "change" and effective_from == timeline[0].effective_from:
        return "start"
    return kind
