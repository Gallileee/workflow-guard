# Array writes and `delete` (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script check that collects what's wrong in an array and
fails on it. Today `push` doesn't change the array, so

```js
const problems = []
if (data.permission !== 'admin') problems.push('not admin')
if (problems.length > 0) core.setFailed(problems.join(', '))
```

reads as if a commenter who can't write gets through (the array stays empty): a finding that
isn't there. `delete o.ok` has the same hole (the property stays), and `a[0] = v` makes the
whole array unknown.

**Architecture:** one copy-on-write path for every change to an object of the script. `_put`
already copies plain objects along the chain `root.k1.k2` when nothing else sees them
(`_alone`); it learns lists (an index from 0 up to the length) and a "remove this key" change.
A method call on an array held in a name (`a.push(...)`, `o.list.pop()`) walks the same chain:
`push`, `unshift`, `pop` and `shift` make the new array (and their result: the new length or
the element taken out); the other methods that change an array in place (`splice`, `sort`,
`reverse`, `fill`, `copyWithin`) make every name that can see it unknown, as a shared write
does today. `Object.assign(target, ...)` makes its target's names unknown. `delete o.k` /
`delete o[k]` removes the key the same way (result `true`); on anything else the names that
see it become unknown.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** PROGRESS.md 2026-12-16, next step 2.

## Global Constraints

- `src/workflow_guard/jscript.py`; tests in `tests/test_jscript.py`.
- v0.44.0 is tagged: version 0.44.0 → 0.45.0, new CHANGELOG section; date the v0.44.0 heading
  (2026-12-16).
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; `release_check.py` 0 errors.
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").

## Acceptance criteria

1. The `problems.push` check above fails for a stranger (and passes for nobody); `unshift`
   too; `pop`/`shift` take the element out and give it back.
2. `push` gives the new length; `pop`/`shift` on an empty array give `undefined`.
3. `a[0] = v` and `a[a.length] = v` on an array of the script are followed; a write past the
   end (a hole) or to `length` makes it unknown.
4. `delete o.ok` / `delete o['ok']` removes the key (reads `undefined` after); `delete` on a
   property of something not the script's own makes that name unknown.
5. Sharing stays honest: `const b = a; b.push(1)` makes `a` unknown too (not unchanged);
   an array kept inside an object, a Map or a promise is not copied.
6. `splice`/`sort`/`reverse`/`fill` and `Object.assign(o, ...)` make the names that see the
   array/object unknown instead of leaving them unchanged.
7. Every test that passes today still passes.

## Tasks

- [ ] Failing tests for 1–6.
- [ ] `_put` → `_change` (set or remove; dicts and lists); shared fallback `_spoil`.
- [ ] Array method calls on a name's array (`_array_call`), `Object.assign`, `delete`.
- [ ] Docs: README limits/how it works, CHANGELOG v0.45.0 (+ date v0.44.0), version bump,
      PROGRESS entry.
- [ ] Verify: pytest, ruff, release_check, a corpus of public workflows vs main, mutants.
