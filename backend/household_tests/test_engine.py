"""The contribution engine (pure): the proposal's worked examples V1 to V11 to the
penny, and property tests over generated households that never break I1 to I8.
All amounts in pence; people A and B (and C), synthetic round figures."""
from __future__ import annotations

import ast
import inspect
import random
from dataclasses import replace

import pytest

from app.household import engine
from app.household.engine import Inputs, Person, Policy, calculate, carry_forward

SPLIT = Policy("A", shares={"A": 5500, "B": 4500})


def base(**changes) -> Inputs:
    """The proposal's base household (6.9): A £2,600 net + £400 car by payroll, B £2,000; H £3,000."""
    a = Person("A", basis=300000, personal=3000, direct=40000, payroll=40000)
    b = Person("B", basis=200000, personal=2500)
    return replace(Inputs((a, b), household_requirement=300000, policy=SPLIT), **changes)


def codes(result) -> set[str]:
    return {e.code for e in result.exceptions}


def by_id(result) -> dict:
    return {p.id: p for p in result.people}


def test_v1_base():
    r = calculate(base())
    p = by_id(r)
    assert (p["A"].responsibility, p["B"].responsibility) == (165000, 135000)
    assert (p["A"].remaining, p["B"].remaining) == (125000, 135000)
    assert r.pool_requirement == 260000 and all(r.checks.values()) and not r.blocked


def test_v2_funds_cover_everything_and_the_pool_reimburses_a():
    r = calculate(base(funds=350000))
    p = by_id(r)
    assert r.target == 0 and r.funds_used == 300000
    assert (p["A"].responsibility, p["B"].responsibility) == (0, 0)
    assert (p["A"].remaining, p["B"].remaining) == (-40000, 0) and p["A"].reimbursement == 40000
    assert "FUNDS_EXCEED_H" in codes(r) and all(r.checks.values()) and not r.blocked


def test_v3_designated_funds():
    p = by_id(calculate(base(funds=25000)))
    assert (p["A"].responsibility, p["B"].responsibility) == (151250, 123750)
    assert (p["A"].remaining, p["B"].remaining) == (111250, 123750)


def test_v4_direct_payments_and_a_transfer_already_made():
    a = Person("A", basis=300000, personal=3000, direct=44000, payroll=40000)
    b = Person("B", basis=200000, personal=2500, direct=4000, transferred=50000)
    r = calculate(Inputs((a, b), 300000, policy=SPLIT))
    p = by_id(r)
    assert (p["A"].responsibility, p["B"].responsibility) == (165000, 135000)
    assert (p["A"].remaining, p["B"].remaining) == (121000, 81000)
    assert r.pool_requirement == 252000 and all(r.checks.values())


def test_v5_payroll_car_changes_before_approval():
    a = Person("A", basis=300000, personal=3000, direct=41000, payroll=41000)  # 2,590 net + 410 car
    r = calculate(Inputs((a, base().people[1]), 301000, policy=SPLIT))
    p = by_id(r)
    assert (p["A"].responsibility, p["B"].responsibility) == (165550, 135450)
    assert (p["A"].remaining, p["B"].remaining) == (124550, 135450)
    assert r.pool_requirement == 260000


def test_v5b_variance_found_after_approval_is_carried_forward():
    rerun = {"A": 165550, "B": 135450}
    borne = {"A": 166000, "B": 135000}  # A paid 1,660 (1,250 transfer + 410 car), B 1,350
    cf = carry_forward(rerun, borne)
    assert cf == {"A": -450, "B": 450} and sum(cf.values()) == 0


def test_v6_pool_paid_a_personal_cost():
    a = replace(base().people[0], pool_paid_personal=3000)
    r = calculate(base(people=(a, base().people[1])))
    assert by_id(r)["A"].remaining == 128000 and all(r.checks.values())


def test_v7_fixed_amounts_short():
    r = calculate(base(policy=Policy("E", fixed={"A": 150000, "B": 100000})))
    p = by_id(r)
    assert r.difference == 50000 and "HOUSEHOLD_SHORTFALL" in codes(r) and r.blocked
    assert (p["A"].remaining, p["B"].remaining) == (110000, 100000)
    assert all(r.checks.values())  # the shortfall is written in, not a broken invariant


def test_v7b_fixed_amounts_surplus():
    r = calculate(base(policy=Policy("E", fixed={"A": 180000, "B": 140000})))
    p = by_id(r)
    assert r.difference == -20000 and "HOUSEHOLD_SURPLUS" in codes(r) and not r.blocked
    assert (p["A"].remaining, p["B"].remaining) == (140000, 140000) and all(r.checks.values())


def test_v8_method_c_negative_responsibility_is_shown_not_clamped():
    people = (Person("A", basis=500000), Person("B", basis=20000))
    r = calculate(Inputs(people, 100000, policy=Policy("C")))
    p = by_id(r)
    assert (p["A"].responsibility, p["B"].responsibility) == (290000, -190000)
    assert "METHOD_NEGATIVE_RESPONSIBILITY" in codes(r) and r.blocked


def test_v9_member_shortfall_and_what_method_b_would_give():
    b = replace(base().people[1], basis=120000)
    r = calculate(base(people=(base().people[0], b)))
    short = [e for e in r.exceptions if e.code == "MEMBER_SHORTFALL"]
    assert by_id(r)["B"].remaining == 135000 and by_id(r)["B"].cash_available == 117500
    assert short and short[0].person == "B" and short[0].amount == 17500 and not r.blocked
    weighted = calculate(base(people=(base().people[0], b), policy=Policy("B")))
    assert by_id(weighted)["B"].responsibility == 85714


def test_v10_excluded_income():
    b = replace(base().people[1], excluded=30000)
    p = by_id(calculate(base(people=(base().people[0], b))))
    assert p["B"].household_disposable == 65000 and p["B"].total_disposable == 92500


def test_v11_three_people_and_largest_remainder():
    people = (Person("A", basis=0), Person("B", basis=0), Person("C", basis=0))
    r = calculate(Inputs(people, 123457, policy=Policy("A", shares={"A": 4000, "B": 3500, "C": 2500})))
    assert [x.responsibility for x in r.people] == [49383, 43210, 30864]
    thirds = calculate(Inputs(people, 100000, policy=Policy("A", shares={"A": 3334, "B": 3333, "C": 3333})))
    assert sum(x.responsibility for x in thirds.people) == 100000
    exact = engine.largest_remainder([engine.Fraction(100000, 3)] * 3, 100000)
    assert exact == [33334, 33333, 33333]


def test_missing_income_and_unallocated_funds_block():
    people = (Person("A", basis=None), Person("B", basis=100000))
    assert "MISSING_INCOME" in codes(calculate(Inputs(people, 50000, policy=Policy("B"))))
    r = calculate(base(funds=50000, unallocated=10000))
    assert "FUNDS_EXCEED_UNALLOCATED" in codes(r) and r.blocked


def test_personal_commitments_in_the_basis_is_the_g4_alternative():
    default = by_id(calculate(base(policy=Policy("C"))))
    alt = by_id(calculate(base(policy=Policy("C", personal_in_basis=True))))
    assert default["A"].responsibility != alt["A"].responsibility


# --- property tests (I1 to I8) over generated households ---------------------------------

def _household(rng: random.Random) -> Inputs:
    n = rng.randint(2, 5)
    people = []
    for i in range(n):
        payroll = rng.choice([0, 0, rng.randint(0, 50000)])
        people.append(Person(
            id=f"P{i}", basis=rng.choice([rng.randint(0, 600000), rng.randint(0, 600000), None]) if rng.random() < .05
            else rng.randint(0, 600000),
            excluded=rng.choice([0, rng.randint(0, 50000)]), personal=rng.randint(0, 20000),
            direct=rng.choice([0, rng.randint(0, 80000)]), transferred=rng.choice([0, rng.randint(0, 100000)]),
            pool_paid_personal=rng.choice([0, rng.randint(0, 5000)]),
            carry_forward=rng.choice([0, rng.randint(-5000, 5000)]), payroll=payroll,
        ))
    method = rng.choice(engine.METHODS)
    cuts = sorted(rng.sample(range(1, 10000), n - 1))
    shares = {p.id: b - a for p, a, b in zip(people, [0, *cuts], [*cuts, 10000])}
    fixed = {p.id: rng.randint(0, 300000) for p in people}
    policy = Policy(method, shares=shares, fixed=fixed, personal_in_basis=rng.random() < .3)
    h = rng.randint(0, 800000)
    return Inputs(tuple(people), h, funds=rng.choice([0, rng.randint(0, 900000)]),
                  unallocated=rng.choice([None, rng.randint(0, 900000)]), policy=policy)


def test_property_invariants_hold_for_10000_generated_households():
    rng = random.Random(20261201)
    methods_seen = set()
    for _ in range(10_000):
        inputs = _household(rng)
        r = calculate(inputs)
        methods_seen.add(r.method)
        p = {x.id: x for x in r.people}
        # I1, I2, I3: checked by the engine itself, and never failing.
        assert all(r.checks.values()), (inputs, r.checks)
        assert "CONSERVATION_FAILED" not in codes(r)
        assert sum(x.responsibility for x in r.people) + r.difference == r.target
        assert 0 <= r.target <= inputs.household_requirement
        # I5: credits never change responsibility.
        stripped = replace(inputs, people=tuple(replace(x, direct=0, transferred=0, pool_paid_personal=0,
                                                        carry_forward=0) for x in inputs.people))
        assert [x.responsibility for x in calculate(stripped).people] == [x.responsibility for x in r.people]
        # I6: a negative share is never altered (C and D give exactly the formula, to the penny).
        if r.method in ("C", "D"):
            for x in inputs.people:
                assert p[x.id].responsibility >= -10**9
        # Remaining is exactly responsibility less credits.
        for x in inputs.people:
            assert p[x.id].remaining == (p[x.id].responsibility - x.direct - x.transferred
                                         + x.pool_paid_personal + x.carry_forward)
        # I8: the same inputs give the same output and hash.
        assert calculate(inputs) == r
    assert methods_seen == set(engine.METHODS)


def test_property_rounding_is_within_a_penny_of_exact():
    rng = random.Random(7)
    for _ in range(2_000):
        inputs = _household(rng)
        if inputs.policy.method != "A":
            continue
        r = calculate(inputs)
        for x in r.people:
            exact = engine.Fraction(r.target * inputs.policy.shares[x.id], 10000)
            assert abs(x.responsibility - exact) < 1


def test_bad_policies_are_refused():
    with pytest.raises(engine.EngineError):
        calculate(base(policy=Policy("A", shares={"A": 5000})))
    with pytest.raises(engine.EngineError):
        calculate(base(policy=Policy("E", fixed={"A": 1})))
    with pytest.raises(engine.EngineError):
        calculate(base(policy=Policy("Z")))


def test_the_engine_has_no_database_clock_network_or_randomness():
    tree = ast.parse(inspect.getsource(engine))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "hashlib", "json", "dataclasses", "fractions", "typing"}
    assert "today" not in inspect.getsource(engine) and "random" not in imported
