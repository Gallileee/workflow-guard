# Writes to an object's property (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script check that writes into an object of its own
(`const state = {}; state.allowed = ...; if (!state.allowed) core.setFailed(...)`) and one that
keeps the API call's promise in a property (`state.p = github.rest...(); await state.p`), as it
already does for a name (`p = github.rest...()`, v0.43.0). Today `_assign` makes the whole
object unknown on any member write.

**Architecture:** values stay immutable Python objects (one env per path shares them), so a
write is copy-on-write: `o.a.b = v` builds a new `o.a` with `b` set, a new `o` with that `a`,
and binds `o` to it. That is only right when nothing else can see the old objects, so JS
reference semantics are handled by identity: every plain object on the way (`o`, `o.a`) must be
reached exactly once from all the values the evaluator holds (the env's names, including the
caller's names a function's parameter or local hides, a required file's names kept by its
functions, the thrown reason), and the written value must not reach them (`o.self = o`). An
object bound to two names, passed to a function of the script that kept it, stored in an array,
a Map/Set, a promise or another object is shared that way, and then the write falls back: the
target name and every name whose value reaches one of those objects become unknown (today only
the target name did, which left the other names stale).

`state.p = <promise>` (when `_kept` holds) settles at once like `_keep` and stores
`_Promise(True, v)` / `_Promise(False, reason)` per path; `await state.p`, `.catch`, etc.
already unwrap a promise read from a property (`_settle` ends in `_unwrap`).

JS order: the key expressions (`o[k]`) are evaluated before the value; if the value changes
what `o` holds, the write falls back.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md 2026-12-11 entry ("promises kept by an assignment"), next step 2.

## Global Constraints

- Single file: `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- Version stays 0.43.0 (not tagged yet); the change goes into the CHANGELOG v0.43.0 section.
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean;
  `scripts/release_check.py` 0 errors.
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. `o.x = v`, `o['x'] = v` (a key known to be a string) and `o.a.b = v` (when `o.a` is a known
   plain object) on a plain object of the script update it; other properties stay known.
2. `o.p = <permission call>` then `await o.p`, `o.p.catch(...)`, `Promise.allSettled([o.p])`
   decide as `const p = <permission call>`; the 404's reason goes with `o.p`.
3. Aliased (`const b = a`, a parameter of a function that writes it, `[o]`, `{ o }`,
   `new Set([o])`, a promise of it, `o.self = o`): the write falls back, and every name that
   can see the object becomes unknown, not stale.
4. An unknown key (`o[k]` with `k` unknown or a number), `__proto__`, a missing or non-object
   middle (`o.a.b` with `o.a` undefined), an array, a Map: fall back (unknown).
5. Foreign values (`context`, a spread of one: `{ ...context.repo }`, `github`, `core`,
   `process.env`) are as today: the written name becomes unknown, nothing else changes.
6. Compound operators (`o.n += 1`, `o.x ||= v`) write an unknown value to that property only.
7. A function writing an outer object (`function mark() { state.ok = true }`) changes it for
   the caller; a function's own local object doesn't leak.

## Out of scope

- `delete o.x`, `o.n++`, array element writes (`a[0] = v`, `a.length = 0`): unchanged.
- An object passed to a call that isn't followed (`lib.register(o)`): the callee could keep
  and change it later; reads already ignore that, and so do writes.

## Review Focus

- The identity count: a shared container reached twice must count its contents twice (or
  fall back); traversal must not loop on a cycle.
- A parameter that shadows the caller's name of the same object (`function f(o) { o.x = 1 }; f(o)`).
- Loops over unknown lists that keep changing a property (`_MAX_ROUNDS`).

## Corpus survey

Of 446 github-script steps in the three corpora, 35 ask the permission API; none of them writes
its result into an object. One (a dispatch helper) writes properties of a plain object after
the check (`inputs.providers = ...`), which doesn't change the decision.
