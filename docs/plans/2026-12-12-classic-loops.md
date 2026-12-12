# Classic loops and counters (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script check written with `while (...)`, `for (init; test;
update)` and `++`/`--`. Today the parser gives up on all three, so the whole step falls back to
the text guess. In the three corpora 6 of the 12 github-script steps not followed stop on
exactly this (5 classic `for` loops, 1 `while`).

**Architecture:** one loop runner for `while` and `for` (the `for...of` runner stays): each
round evaluates the test on every path, paths where it may be false leave the loop, the others
run the body and then the update. A round whose states were all seen before ends the loop. A
loop with known values runs round by round (a counter `i < 3` runs three times); one that hasn't
settled after `_WIDEN_AFTER` rounds is widened: every name whose value differs from what it held
when the loop started becomes unknown, which settles in a round or two. The same widening
replaces the "give up after 8 rounds" of `for...of` over an unknown list (PROGRESS next step 3).
`++`/`--` read the target, write the number one up/down through the existing assignment path
(`_assign`, so a property of an object of the script is copy-on-write as in v0.43.0), and give
the old (postfix) or new (prefix) number. `<`, `<=`, `>`, `>=` on two numbers or two strings
are computed (everything else stays unknown).

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md 2026-12-11 "writes to an object's property", next steps 2 and 3.

## Global Constraints

- `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- Version stays 0.43.0 (not tagged yet): the change goes into the CHANGELOG v0.43.0 section.
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; `scripts/release_check.py`
  0 errors. The three corpora: no finding lost, any new one explained.
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. `while (test) body` and `for (init; test; update) body` (each part optional; `let`/`const`/
   `var` or an expression in init) are followed; `break` and `continue` work (continue runs the
   update). `do...while`, `for...in` and labels stay unsupported.
2. `x++`, `x--`, `++x`, `--x` on a name or a property (`o.n++`, `o[k]++` with `k` a name or a
   literal) write the number; postfix gives the old number, prefix the new one. A non-number
   gives JS's number where it's known (undefined → NaN, null → 0, booleans) and unknown
   otherwise.
3. A loop over known values runs exactly (`for (let i = 0; i < 3; i++)` three times); a loop
   with an unknown test (`while (!done)` with `done` set from the API) runs until no new state
   turns up; a long or endless counter is widened, not given up on.
4. `for...of` over an unknown list with a counter (`n++` / `n = n + 1`) settles by widening.
5. A permission check inside such a loop decides as it does in straight-line code (a retry
   loop around `getCollaboratorPermissionLevel` that fails on a no still fails).

## Tasks

- [ ] Failing tests for 1–5 (and move `while (true) { break }`, the classic `for` and `x++`
      out of the "doesn't follow" list).
- [ ] Parser: `while`, classic `for` (`_Node("loop", None, (init, test, update, body))`),
      prefix/postfix `++`/`--` as `_Node("update", (op, prefix), (target,))`.
- [ ] Evaluator: `_loop`, `_widen`, `_update`, comparisons; `for...of` uses `_widen`.
- [ ] Corpora: compare with main; README limits, CHANGELOG, PROGRESS.

## Out of scope

`do...while`, `for...in`, labels, `delete`, array element writes (`a[0] = v`, `a.push(v)`).
