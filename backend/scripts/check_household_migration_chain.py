#!/usr/bin/env python3
"""The household chain keeps the same rules as Securo's (LuxForge fork).

Reuses scripts/check_migration_chain.py for one base, one head, no duplicate
ids and no dangling down_revision, and adds the household naming rules:
revision ids are `hh_NNNN`, numbered from hh_0001 without gaps, each file is
named after its id, and each names the Securo revision it needs
(`requires_securo = "NNN"`).
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSIONS_DIR = HERE.parent / "household_migrations" / "versions"

_spec = importlib.util.spec_from_file_location("check_migration_chain", HERE / "check_migration_chain.py")
assert _spec and _spec.loader
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

_ID = re.compile(r"^hh_(\d{4})$")
_REQUIRES = re.compile(r"^requires_securo(?:\s*:\s*[^=]+)?\s*=\s*['\"](\d{3,})['\"]", re.M)


def check(versions_dir: Path) -> list[str]:
    errors = [
        e for e in _base.check(versions_dir)
        # Securo's filename rule splits at the first underscore; ours is below.
        if "keep them the same so the directory sorts" not in e
    ]
    revisions, _ = _base.load_revisions(versions_dir)
    numbers = []
    for rev in revisions:
        match = _ID.match(rev.revision)
        if match is None:
            errors.append(f"{rev.name}: revision id {rev.revision!r} is not hh_NNNN")
            continue
        numbers.append(int(match.group(1)))
        if not rev.name.startswith(f"{rev.revision}_"):
            errors.append(f"{rev.name}: filename must start with {rev.revision}_")
        if _REQUIRES.search(rev.path.read_text(encoding="utf-8")) is None:
            errors.append(f"{rev.name}: no `requires_securo = \"NNN\"` (the Securo revision it needs)")
    if numbers and sorted(numbers) != list(range(1, len(numbers) + 1)):
        errors.append(f"household revisions must be hh_0001 to hh_{len(numbers):04d} without gaps: {sorted(numbers)}")
    for rev in revisions:
        match = _ID.match(rev.revision)
        if match and int(match.group(1)) > 1:
            expected = f"hh_{int(match.group(1)) - 1:04d}"
            if rev.down_revision != expected:
                errors.append(f"{rev.name}: down_revision must be {expected!r}, not {rev.down_revision!r}")
        if match and int(match.group(1)) == 1 and rev.down_revision is not None:
            errors.append(f"{rev.name}: hh_0001 must be the base (down_revision = None)")
    return errors


def main() -> int:
    versions_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else VERSIONS_DIR
    problems = check(versions_dir)
    if problems:
        print("Household migration chain is broken:\n", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    revisions, _ = _base.load_revisions(versions_dir)
    print(f"Household migration chain is a single line: {len(revisions)} migrations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
