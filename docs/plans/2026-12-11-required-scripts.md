# Helper scripts of the repository (jscript) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** WG010 follows a github-script permission check that lives in a file of the repository
(`const check = require('./.github/scripts/check.js'); await check({ github, context, core })`).

**Architecture:** `jscript.run` takes a `read(path) -> str | None` for repository files. A
`require()` of a relative path (or `${process.env.GITHUB_WORKSPACE}/...`) loads that file once:
its top level runs in an env with `module` / `exports`, and `module.exports = ...`,
`module.exports.x = ...`, `exports.x = ...` set what `require` returns. A function the file
exports keeps the file's top-level names (`_Fn.scope`) and its folder (`_Fn.home`, for a
`require` inside it). `rules.py` reads the files from the repository root of the workflow and
adds their text to the gates that decide whether a step asks the permission API.

**Tech Stack:** Python 3, pytest, ruff (no new dependencies).

**Spec:** ROADMAP.md / README limits: "A check in a script of the repository
(`require('./.github/scripts/check.js')`) isn't recognised". Real use: the public corpus has
`require('./.github/scripts/implement-collector/check-user-permission.js')` and
`` require(`${process.env.GITHUB_WORKSPACE}/.github/scripts/pr-checks.cjs`) ``.

## Global Constraints

- Code in `src/workflow_guard/jscript.py`, `rules.py`, `workflow.py` (Step gets the repo root);
  tests in `tests/test_jscript.py` and `tests/test_wg010.py`.
- `pytest -q -W error`, `ruff check`, `ruff format --check` clean; version 0.42.0 with a
  CHANGELOG section; the v0.41.0 heading gets its release date (2026-12-06).
- Anything not followed stays `Unsupported` or UNKNOWN (never a made-up "fails").
- Only files inside the repository root are read (no `..` out of it, no symlink out of it),
  at most 256 kB each.

## Acceptance criteria

1. `module.exports = async ({ github, context, core }) => {...}` with a permission check that
   fails on a no: the step counts as a check (no WG010 finding for the job after it).
2. The same file letting `read` through: the job is reported.
3. `const { check } = require(...)` with `module.exports = { check }`, `exports.check = ...`,
   and `require('./x.js')(args)` written in place all work.
4. A helper function declared at the file's top level is visible inside the exported function;
   a top-level name of the file never leaks into the workflow's script.
5. Relative paths resolve from the repository root in the workflow and from the file's own
   folder inside a file; `.js` is tried when the path has no extension.
6. A missing file, a path out of the repository, or a file the evaluator can't follow:
   the same as before (unknown call / text guess).
7. `require('fs')` and other packages stay unknown values.

## Review Focus

- A `require` cycle (a.js requires b.js requires a.js): Unsupported, not a hang.
- `../../etc/passwd`-style paths: never read outside the root.
- A file whose top level calls unknown things (`const fs = require('fs')`): still loads.
- `github` passed as a parameter still keeps `const p = github.rest...()` as a promise.
- The same workflow script with two different repositories (lru_cache key includes the root).

### Task 1: require() in jscript

- [ ] Failing tests in `tests/test_jscript.py` (`run(..., read=files.get)`): criteria 1-5, 7,
      cycle, missing file.
- [ ] `run(script, values, association, encoding="json", read=None)`; `_require(spec, env)`;
      `_assign` handles `module.exports` / `exports.x`; `_invoke` uses `fn.scope` / `fn.home`.
- [ ] Tests pass; commit.

### Task 2: rules read the files

- [ ] Failing tests in `tests/test_wg010.py` with a tmp repository (`.github/workflows/x.yml`
      plus `.github/scripts/check.js`): criteria 1, 2, 6 (outside the root).
- [ ] `Step.repo` (root folder, not compared); `_required_texts(step)`; `_js_run(script,
      encoding, repo)`; `_asks` / `_js_looks` see the files' text.
- [ ] Tests pass; README, CHANGELOG, version; commit.
