"""Targeted mutation testing: every critical rule must be guarded by a test that fails.

Applies one textual mutant at a time from tests/mutants.toml, runs the test suite, restores
the file byte-for-byte, and fails if any mutant survives (a surviving mutant = a missing test).

Speed: each mutant first runs only the test files that mention the mutated module. A failure
there already proves the mutant is caught. Only if they all pass does the full suite run, so a
mutant is reported SURVIVED only when the whole suite passes, exactly as before.

  uv run python scripts/mutate.py            # all mutants
  uv run python scripts/mutate.py video      # only mutants whose file path contains "video"
  MUTATE_SHARD=2/4 uv run python scripts/mutate.py   # every 4th mutant, starting at the 2nd (CI)
"""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# uv from PATH, exactly as scripts/check runs it.
PYTEST = ["uv", "run", "--frozen", "pytest", "-q", "-x", "-p", "no:cacheprovider", "tests"]


def related_tests(file: str) -> list[str]:
    """Test files that mention the mutated module by name (e.g. "payments" for payments.py)."""
    stem = Path(file).stem
    if stem == "__init__":
        stem = Path(file).parent.name
    return sorted(
        str(t.relative_to(ROOT))
        for t in (ROOT / "tests").rglob("test_*.py")
        if stem in t.read_text(encoding="utf-8")
    )


def fails(args: list[str]) -> bool:
    r = subprocess.run(  # noqa: S603  (fixed argv, no shell)
        args, cwd=ROOT, capture_output=True, text=True, check=False
    )
    return r.returncode != 0


def main() -> int:
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    spec = tomllib.loads((ROOT / "tests" / "mutants.toml").read_text(encoding="utf-8"))
    mutants = [m for m in spec["mutant"] if only in m["file"]]
    shard = os.environ.get("MUTATE_SHARD", "")
    if shard:  # "i/n": this runner takes every n-th mutant, so n runners cover all of them
        i, n = (int(x) for x in shard.split("/"))
        mutants = mutants[i - 1 :: n]
        print(f"shard {i}/{n}: {len(mutants)} mutants")
    survivors = []
    for m in mutants:
        path = ROOT / m["file"]
        src = path.read_bytes()
        text = src.decode()
        if text.count(m["old"]) != 1:
            print(f"STALE    {m['file']}: pattern not found exactly once: {m['old'][:60]!r}")
            survivors.append(m)
            continue
        path.write_bytes(text.replace(m["old"], m["new"]).encode())
        try:
            near = related_tests(m["file"])
            killed = bool(near) and fails([*PYTEST[:-1], *near])
            if not killed:
                killed = fails(PYTEST)
        finally:
            path.write_bytes(src)
        print(("KILLED  " if killed else "SURVIVED"), m["file"], "|", m["why"])
        if not killed:
            survivors.append(m)
    print(f"\n{len(mutants) - len(survivors)}/{len(mutants)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    sys.exit(main())
