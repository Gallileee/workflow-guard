# Promises kept in a name (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script permission check that starts the API call first and
handles the promise later (`const p = github.rest...(); const r = await p.catch(() => null)`).

**Architecture:** A declaration whose value is a promise call (a `github.*` API call,
`Promise.resolve/reject/all/allSettled`, a `.then/.catch/.finally` chain, a call to an `async`
function of the script) binds a `_Promise(ok, value)`: the path splits at once into fulfilled
and rejected, as every other branch does, and the rejection's reason moves into the promise.
`await`, the handlers, `Promise.all` / `Promise.allSettled`, and a top-level `return` unwrap it.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md "Next steps" item 2 (first half: promises kept in a name).

## Global Constraints

- Single file: `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; version 0.41.0 with a
  CHANGELOG section; the v0.40.0 heading gets its release date (2026-12-05).
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. `const p = <permission call>` then `await p`, `await p.catch(...)`, `p.then(ok, fail)`,
   `await Promise.allSettled([p])`, `await Promise.all([p, q])` decide the same as the call
   written in place.
2. The 404's reason reaches `catch (e)` / `.catch(e => ...)` through the name.
3. Without `await`, a promise is a value: `p.data` is `undefined`, `p` is truthy.
4. A fulfilled promise awaited twice gives the same value; a rejected one throws both times.
5. `return p` at the top level: github-script awaits it (a rejection fails the step).
6. A kept rejected promise that is never handled does not count as failing the step
   (whether Node crashes on it depends on timing; documented as a limit).
7. Plain unknown calls (`require('fs')`, `exec.exec(...)`) are not turned into promises.

## Review Focus

- `Promise.all` with two rejected promises of different reasons → reason UNKNOWN.
- A promise kept inside a function and returned from an `async` function, then awaited.
- `.then(() => p)`: a handler returning a kept promise is adopted.
- A kept promise inside a `for...of` body must still converge (deterministic repr).
- A pattern target (`const { data } = github...()` without await) keeps today's behaviour.

---

### Task 1: `_Promise` values

**Files:** Modify `src/workflow_guard/jscript.py`; Test `tests/test_jscript.py`.

**Interfaces:** Produces `_Promise(ok: bool, value: object)`; `_unwrap(values) ->
(fulfilled: list[(env, value)], rejected: list[env])`; `_kept(node, env) -> bool`.

- [ ] Write failing tests: `test_kept_promises_in_checks_that_fail_on_a_no` (criteria 1, 2
  with `result()` → `(fails, asked) == (True, True)`) and `test_kept_promises` (criteria 3–7
  and the Review Focus lines, `(script, fails)` pairs with "only there" twins via `THREW`).
- [ ] Run `pytest tests/test_jscript.py -q`: the new cases fail.
- [ ] Implement: `_Promise`; `_kept`; declaration binding in `_statement_inner`; `_unwrap` in
  `await`, the end of `_settle` (covers names, handlers' results and async returns),
  `Promise.all` in `_call_known`, top-level `return` in `run`; `_member` on a promise →
  `undefined`; `_truthy` → true.
- [ ] Run the full suite, ruff, the three corpora (same output as main), mutation checks.
- [ ] README (How it works / limits), CHANGELOG v0.41.0, version, PROGRESS entry; commit.
