# Known issues

Things I noticed but decided not to fix on the spot, per TASKS.md's rule
against self-assigned bug hunts: noted here instead, unless they break the
current phase or turn a test red.

## ruff's default rule set (resolved 2026-12-16)

`docs/BUILD_PLAN.md`'s Phase 0 asks for "ruff (lint and format check)." I
wired up `ruff check` in CI (`backend/pyproject.toml` pins a conservative
`select = ["E4", "E7", "E9", "F"]` -- pyflakes plus the pycodestyle error
codes -- specifically so adding lint to an existing codebase doesn't also
silently pull in style rules).

`ruff format --check` was deferred on 2026-12-15 because running it for
real touched ~33 files and ~930 lines, too big to fold silently into that
run's hygiene commit. Ran it for real on 2026-12-16 as its own commit
(mechanical -- line wraps, trailing commas, no behavior change), confirmed
all 264 tests still pass, and added `ruff format --check` to CI and to
`make lint`.

Also flagged while running the wider rule set once to see what it'd find
(not acted on, same reasoning): `DTZ003` (`datetime.utcnow()` used
throughout the backend instead of a timezone-aware call) and `BLE001` (one
bare `except Exception` in `app/main.py`'s `/readyz`-equivalent health
check). Both are pre-existing, neither breaks a test, and the datetime one
in particular touches enough call sites that it's a real review item, not
a drive-by fix.
