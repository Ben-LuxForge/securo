"""The household contribution engine (proposal section 6).

Pure: plain dataclasses of integer pence in, a result object out. No database,
clock, network or randomness. The same inputs always give the same output and
the same hash (I8). Nothing here is decided by a model or an outside service.

Stage 1 (responsibility, 6.2): what each person should bear of the household
requirement T = H - Fu, by method A to E. Stage 2 (settlement, 6.3): what each
person still has to transfer once their direct payments, transfers already made,
personal costs the pool paid and carry-forward are counted. The two are always
kept apart (I5): credits never change responsibility.

Every run checks invariants I1 to I3 and reports them; a failure is
CONSERVATION_FAILED, which blocks and cannot be overridden (it means a bug).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from typing import Optional, Sequence

METHODS = ("A", "B", "C", "D", "E")
VERSION = "1"  # stored with every plan revision; bump when a rule changes the figures
BLOCKS, WARNING, INFO = "blocks", "warning", "info"


@dataclass(frozen=True)
class Person:
    """One contributor for one month. All amounts in pence."""

    id: str
    basis: Optional[int]          # B: included net income + deductions paying household commitments; None = no income
    excluded: int = 0             # E: excluded income (shown, never split)
    personal: int = 0             # P: personal commitments
    direct: int = 0               # X: direct payments toward household commitments
    transferred: int = 0          # K: transfers already made into the pool this month
    pool_paid_personal: int = 0   # Q: personal commitments the pool paid
    carry_forward: int = 0        # CF: from the previous closed month
    net_into_own: Optional[int] = None  # expected net pay into own accounts (6.5); defaults to basis - payroll
    payroll: int = 0              # the part of basis that is payroll deductions (not cash in hand)


@dataclass(frozen=True)
class Policy:
    """How the month is split. Shares are basis points by person id (10000 = 100%)."""

    method: str = "A"
    shares: dict[str, int] = field(default_factory=dict)        # A: s_i; D: d_i
    fixed: dict[str, int] = field(default_factory=dict)         # E: amounts in pence
    personal_in_basis: bool = False  # G4 alternative: B to D use B - P instead of B


@dataclass(frozen=True)
class Inputs:
    people: tuple[Person, ...]       # in participant order (date added, then id): ties go to the first
    household_requirement: int        # H
    funds: int = 0                    # F: designated from unallocated cash
    unallocated: Optional[int] = None  # for FUNDS_EXCEED_UNALLOCATED; None = not checked
    policy: Policy = field(default_factory=Policy)


@dataclass(frozen=True)
class Exception_:
    code: str
    severity: str
    message: str
    person: Optional[str] = None
    amount: Optional[int] = None


@dataclass(frozen=True)
class PersonResult:
    id: str
    responsibility: int        # R
    remaining: int             # Rem: > 0 transfer in, < 0 reimbursed
    transfer: int              # max(Rem, 0)
    reimbursement: int         # max(-Rem, 0)
    household_disposable: int  # B - R (6.6)
    total_disposable: int      # B + E - R - P
    cash_available: int        # M (6.5)


@dataclass(frozen=True)
class Result:
    method: str
    funds_used: int            # Fu
    target: int                # T
    pool_requirement: int      # H_pool = H - sum X
    difference: int            # delta (method E only; 0 otherwise)
    people: tuple[PersonResult, ...]
    exceptions: tuple[Exception_, ...]
    checks: dict[str, bool]
    hash: str

    @property
    def blocked(self) -> bool:
        return any(e.severity == BLOCKS for e in self.exceptions)


class EngineError(ValueError):
    """Inputs the engine cannot work with at all."""


def largest_remainder(exact: Sequence[Fraction], total: int) -> list[int]:
    """Whole pence summing to `total`, as close to `exact` as possible.

    Each share is floored; the pence left over go one each to the largest
    fractional parts, ties to the earlier person. Works for negative shares too.
    """
    floors = [int(x // 1) for x in exact]
    left = total - sum(floors)
    if left < 0 or left > len(exact):
        raise EngineError("shares do not add up to the total")
    order = sorted(range(len(exact)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in order[:left]:
        floors[i] += 1
    return floors


def _basis(p: Person, policy: Policy) -> int:
    b = p.basis or 0
    return b - p.personal if policy.personal_in_basis else b


def responsibilities(inputs: Inputs, target: int) -> tuple[list[int], int, list[Exception_]]:
    """Stage 1. Returns R per person, the method E difference, and exceptions."""
    people, policy = inputs.people, inputs.policy
    n = len(people)
    exc: list[Exception_] = []
    if policy.method not in METHODS:
        raise EngineError(f"unknown method {policy.method!r}")
    if policy.method in ("B", "C", "D"):
        for p in people:
            if p.basis is None:
                exc.append(Exception_("MISSING_INCOME", BLOCKS, "No income recorded for this person.", p.id))
    if policy.method == "A":
        shares = [policy.shares.get(p.id) for p in people]
        if None in shares or sum(s or 0 for s in shares) != 10000:
            raise EngineError("method A needs a share for every person, adding up to 100%")
        exact = [Fraction(target * (s or 0), 10000) for s in shares]
        return largest_remainder(exact, target), 0, exc
    if policy.method == "B":
        bases = [max(_basis(p, policy), 0) for p in people]
        if sum(bases) <= 0:
            exc.append(Exception_("MISSING_INCOME", BLOCKS, "Nobody has income to weight by."))
            return [0] * n, target, exc
        exact = [Fraction(target * b, sum(bases)) for b in bases]
        return largest_remainder(exact, target), 0, exc
    if policy.method in ("C", "D"):
        bases = [_basis(p, policy) for p in people]
        spare = sum(bases) - target
        if spare < 0:
            exc.append(Exception_("HOUSEHOLD_SHORTFALL", BLOCKS,
                                  "Everyone's income together is less than the household needs.", amount=-spare))
        if policy.method == "C":
            exact = [Fraction(b) - Fraction(spare, n) for b in bases]
        else:
            shares = [policy.shares.get(p.id) for p in people]
            if None in shares or sum(s or 0 for s in shares) != 10000:
                raise EngineError("method D needs a share for every person, adding up to 100%")
            exact = [Fraction(b) - Fraction(spare * (s or 0), 10000) for b, s in zip(bases, shares)]
        r = largest_remainder(exact, target)
        for p, value in zip(people, r):
            if value < 0:
                exc.append(Exception_(
                    "METHOD_NEGATIVE_RESPONSIBILITY", BLOCKS,
                    "This method gives a negative share: accept it as a transfer between members, switch "
                    "method for this month, set a floor, or change the inputs.", p.id, value))
        return r, 0, exc
    # E: fixed contributions, with an explicit difference line.
    fixed = [policy.fixed.get(p.id) for p in people]
    if None in fixed:
        raise EngineError("method E needs an amount for every person")
    r = [int(f or 0) for f in fixed]
    delta = target - sum(r)
    if delta > 0:
        exc.append(Exception_("HOUSEHOLD_SHORTFALL", BLOCKS,
                              "The fixed amounts are less than the household needs: fund the rest from "
                              "unallocated cash, change the amounts, or accept a funded-later line.", amount=delta))
    elif delta < 0:
        exc.append(Exception_("HOUSEHOLD_SURPLUS", INFO,
                              "The fixed amounts are more than needed: choose where the surplus goes.",
                              amount=-delta))
    return r, delta, exc


def calculate(inputs: Inputs) -> Result:
    people = inputs.people
    if not people:
        raise EngineError("no contributors")
    if len({p.id for p in people}) != len(people):
        raise EngineError("duplicate contributor")
    h, f = inputs.household_requirement, inputs.funds
    if h < 0 or f < 0:
        raise EngineError("amounts are never negative here")
    exc: list[Exception_] = []

    # Stage 1 (6.2).
    if inputs.unallocated is not None and f > inputs.unallocated:
        exc.append(Exception_("FUNDS_EXCEED_UNALLOCATED", BLOCKS,
                              "More is designated than there is unallocated cash.", amount=f - inputs.unallocated))
    fu = min(f, h)
    if f > h:
        exc.append(Exception_("FUNDS_EXCEED_H", INFO, "The excess stays unallocated.", amount=f - h))
    target = h - fu
    r, delta, stage1 = responsibilities(inputs, target)
    exc += stage1

    # Stage 2 (6.3).
    results: list[PersonResult] = []
    for p, ri in zip(people, r):
        rem = ri - p.direct - p.transferred + p.pool_paid_personal + p.carry_forward
        b = p.basis or 0
        net_own = p.net_into_own if p.net_into_own is not None else b - p.payroll
        m = net_own + p.excluded - p.personal
        results.append(PersonResult(
            id=p.id, responsibility=ri, remaining=rem, transfer=max(rem, 0), reimbursement=max(-rem, 0),
            household_disposable=b - ri, total_disposable=b + p.excluded - ri - p.personal, cash_available=m,
        ))
        if rem > m:
            exc.append(Exception_("MEMBER_SHORTFALL", WARNING,
                                  "This person's transfer is more than the cash they have this month.",
                                  p.id, rem - m))
    sum_x = sum(p.direct for p in people)
    sum_k = sum(p.transferred for p in people)
    sum_q = sum(p.pool_paid_personal for p in people)
    sum_cf = sum(p.carry_forward for p in people)
    sum_in = sum(x.transfer for x in results)
    sum_re = sum(x.reimbursement for x in results)
    h_pool = h - sum_x
    if sum_re > fu + sum_k:
        exc.append(Exception_("REIMBURSEMENT_CASH_SHORT", BLOCKS,
                              "The pool cannot pay the reimbursements.", amount=sum_re - fu - sum_k))

    checks = {
        "I1_responsibility_sums_to_target": sum(r) + delta == target,
        "I2_target_within_requirement": 0 <= target <= h and fu == min(f, h),
        # Pool conservation, with method E's difference written in explicitly.
        "I3_pool_conservation": fu + sum_k + sum_in - sum_re + delta == h_pool + sum_q + sum_cf,
    }
    if not all(checks.values()):
        exc.append(Exception_("CONSERVATION_FAILED", BLOCKS,
                              "An internal check failed: " + ", ".join(k for k, v in checks.items() if not v)))
    body = {"inputs": _jsonable(inputs), "r": r, "delta": delta, "fu": fu}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return Result(inputs.policy.method, fu, target, h_pool, delta, tuple(results), tuple(exc), checks, digest)


def carry_forward(new_responsibility: dict[str, int], borne: dict[str, int]) -> dict[str, int]:
    """At close (6.4, V5b): what each person carries into next month when the
    month is re-run on actual figures after it was approved and paid."""
    cf = {pid: new_responsibility[pid] - borne.get(pid, 0) for pid in new_responsibility}
    return cf


def _jsonable(inputs: Inputs) -> dict:
    data = asdict(inputs)
    data["people"] = [asdict(p) for p in inputs.people]
    return data


def as_dict(result: Result) -> dict:
    out = asdict(result)
    out["blocked"] = result.blocked
    return out
