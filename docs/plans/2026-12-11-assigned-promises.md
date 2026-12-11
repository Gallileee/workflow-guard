# Promises kept by an assignment (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script permission check that declares the name first and
keeps the API call's promise in it later (`let p; p = github.rest...(); await p.catch(...)`),
exactly as it already follows `const p = github.rest...()` (2026-12-06, v0.41.0).

**Architecture:** `_assign` with a plain `=` and a plain name as target uses the same path as
a declaration: when `_kept(value, env)` holds, the value is settled at once (`_settle`) and
the name gets a `_Promise(True, v)` on each fulfilled path and a `_Promise(False, reason)` on
each rejected one (the reason taken out of the env with `caught()`). The assignment's own value
is that promise, so `(p = call())` used inside an expression is a promise too. The binding code
moves from `_statement_inner` into one helper `_keep` shared by both.

`p = p.catch(...)` (and `.then`/`.finally`) needs nothing more: `_kept` already takes a handler
chain, and `_settle` follows the handler on the promise held by the old `p`.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md 2026-12-06 entry ("promises kept in a name"), next step: the assignment
half.

## Global Constraints

- Single file: `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; version 0.43.0 with a
  CHANGELOG section; the v0.42.0 heading gets its date (2026-12-11);
  `scripts/release_check.py` 0 errors.
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. `let p; p = <permission call>` then `await p`, `await p.catch(...)`, `p.then(ok, fail)`,
   `await Promise.allSettled([p])`, `await Promise.all([p, q])` decide the same as
   `const p = <permission call>`; the 404's reason reaches `catch (e)` / `.catch(e => ...)`.
2. `p = p.catch(() => null)` then `await p`: the handled 404 is a value, as with
   `const q = p.catch(...)`.
3. Without `await` an assigned promise is an object (`p.data` undefined, truthy); a rejected
   one is not thrown where it's assigned, only where it's awaited.
4. Only `=`: `p ||= call()`, `p += ...` stay as today (unknown value). Plain unknown calls
   (`require`, `exec.exec`) assigned to a name stay values.
5. A name of the script's own `github` isn't the API (`_kept` already says so).
6. Assignment in a branch, a loop body or an inner function writing an outer `let` behaves as
   any other assignment there.

## Out of scope (next step)

- A promise kept in an object property (`state.p = github...(); await state.p`): `_assign`
  turns the whole object unknown on any member write, so following it needs object mutation
  first; not trivial, listed in PROGRESS next steps.

## Review Focus

- The assignment as an expression: `const r = await (p = call()).catch(...)`.
- A rejected promise assigned twice (`p = Promise.reject(1); p = Promise.resolve(2)`): the
  first one is dropped unhandled (not a failure, as for `const`).
- Loop convergence with a reassigned promise (`_Promise.__repr__` is deterministic).

---

### Task 1: assignments keep promises

**Files:** Modify `src/workflow_guard/jscript.py`; Test `tests/test_jscript.py`.

- [ ] Write failing tests: `test_assigned_promises_in_checks_that_fail_on_a_no`,
  `test_assigned_promises_that_let_a_stranger_through`, `test_assigned_promises`
  (`(script, fails)` pairs with "only there" twins via `THREW`).
- [ ] Run `pytest tests/test_jscript.py -q`: the new cases fail on main.
- [ ] Implement `_keep(node, env, name) -> (normal_envs_with_values, thrown)`; use it in the
  declaration and in `_assign`.
- [ ] Full suite, ruff, release_check, the three corpora (same output as main), mutation checks.
- [ ] README (How it works / limits), CHANGELOG v0.43.0, version, PROGRESS entry; commit.
