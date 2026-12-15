# Known issues

Things I noticed but decided not to fix on the spot, per TASKS.md's rule
against self-assigned bug hunts: noted here instead, unless they break the
current phase or turn a test red.

## ruff's default rule set reformats ~33 of the backend's ~50 files

`docs/BUILD_PLAN.md`'s Phase 0 asks for "ruff (lint and format check)." I
wired up `ruff check` in CI (`backend/pyproject.toml` pins a conservative
`select = ["E4", "E7", "E9", "F"]` -- pyflakes plus the pycodestyle error
codes -- specifically so adding lint to an existing codebase doesn't also
silently pull in style rules).

I did not add `ruff format --check` to CI yet. Running `ruff format` for
real touches about 33 files and ~930 lines, almost entirely in files that
predate ruff entirely -- mechanical (quotes, line wraps, trailing commas),
not a behavior change, but too large a diff for one commit under the
evening budget, and not something to fold silently into a "repo hygiene"
PR alongside CI/Makefile/workflow additions. It needs its own dedicated,
reviewable commit. Measured 2026-12-15 with:

```
cd backend && ruff format --check .
```

Also flagged while running the wider rule set once to see what it'd find
(not acted on, same reasoning): `DTZ003` (`datetime.utcnow()` used
throughout the backend instead of a timezone-aware call) and `BLE001` (one
bare `except Exception` in `app/main.py`'s `/readyz`-equivalent health
check). Both are pre-existing, neither breaks a test, and the datetime one
in particular touches enough call sites that it's a real review item, not
a drive-by fix.
