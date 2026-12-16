# Block scope for `let`/`const` (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 reads a github-script check the way JavaScript scopes its names. Today a
`let`/`const` declared inside a block (`{ }`, an `if` branch, a loop body, `try`/`catch`/`finally`)
or in a loop head replaces the outer name of the same spelling for the rest of the script, and
a `catch (e)` name outlives its handler. So

```js
let ok = false
if (context.payload.comment.body === '/deploy') { const ok = true; core.info(`${ok}`) }
if (!ok) core.setFailed('not allowed')
```

looks as if it can pass (the inner `ok` leaks out), though it always fails: a finding that
isn't there. The reverse (an inner `let allowed = false` hiding a check's real answer) misses
one.

**Architecture:** the parser records which word declared a name (`declare` nodes keep
`const`/`let`/`var`; `forof` keeps it too). A scoped block runner wraps `_block`: before the
body runs, every name the block declares with `let`/`const` *directly* (not in nested blocks or
functions) is moved out of the way to a hidden slot (as `_invoke` does for a function's locals,
so `_alone`/`_put` still see the outer object and a write through another name stays honest);
on every way out of the block (normal, break, continue, return, throw) the outer value comes
back, or the name goes away if there was none. Loop heads scope their own `let`/`const` around
the whole loop; `catch (e)` scopes `e` to the handler. `var` and function statements keep
today's behaviour (function-scoped). Each round of a loop body is its own scope, so a
`const x` in the body doesn't count as a changing name for `_widen`.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md 2026-12-12, next step 3.

## Global Constraints

- `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- v0.43.0 is tagged: version 0.43.0 → 0.44.0, new CHANGELOG section; also date the v0.43.0
  heading (2026-12-12).
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; `release_check.py` 0 errors.
  The three corpora: no finding lost, any changed one explained.
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. A `let`/`const` in `{ }`, an `if`/`else` branch, a `while`/`for` body, `try`, `catch` or
   `finally` doesn't change the outer name of the same spelling after the block, on any way
   out of it (fall through, `break`, `continue`, `return`, `throw` caught outside).
2. A name declared only inside a block is gone after it (reads as an unknown global).
3. `for (let i ...)` and `for (const x of ...)` don't change an outer `i`/`x`; `for (var i ...)`
   and `var` in a block still do. `catch (e)` doesn't change an outer `e`.
4. Assignments (no declaration) inside a block still change the outer name.
5. Sharing stays honest: `const o = {a: 1}; { const o = {}; } o.a = 2` and a write through an
   alias of an outer object made while an inner name hides it still update/unknown correctly.
6. The two shadowing examples above decide as JavaScript does; the permission-check tests that
   pass today still pass.

## Tasks

- [ ] Failing tests for 1–6 (`test_block_scope`, sharing tests).
- [ ] Parser: declaration word on `declare` and `forof` nodes.
- [ ] `_scoped(body, envs, names)` + `_declared(body)`; use it for block, if, loop bodies,
      try/catch/finally, loop heads, catch name.
- [ ] Docs: README limits/how it works, CHANGELOG v0.44.0 (+ date v0.43.0), version bump,
      PROGRESS entry.
- [ ] Verify: pytest, ruff, release_check, corpora vs main, mutants.
