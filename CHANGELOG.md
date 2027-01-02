# Changelog

Every release of workflow-guard, newest first. Each section is the text of its
[GitHub Release](https://github.com/Gallileee/workflow-guard/releases), with headings one
level deeper; `scripts/release_check.py` checks that the two agree.

## Unreleased

- **GraphQL calls are read** when WG002 and WG003 work out which `permissions:` a job needs, and by `--fix`. The query of
  `github.graphql(...)` or `gh api graphql -f query='...'` is followed through GitHub's schema, and each type it reads has a
  permission: a `PullRequest` needs `pull-requests: read`, its `statusCheckRollup` also `checks: read` and `statuses: read`.
  Before, every job with a GraphQL call was given up on.
- **The permissions of 33 mutations**, 23 of them measured in a repository made for it, as GitHub doesn't document them
  ([docs/graphql-permissions.md](https://github.com/Gallileee/workflow-guard/blob/main/docs/graphql-permissions.md)).
  `resolveReviewThread`, `convertPullRequestToDraft` and `markPullRequestReadyForReview` need `contents: write`, too.
- **`gh pr ready` gets `contents: write`** next to `pull-requests: write`. What `--fix` wrote before made it fail.
- **`gh pr view` and `gh pr checks` get `actions: read`**, without which they fail on a pull request with checks from a workflow.
  `gh pr view --json title,...` gets less than before: no `checks` and `statuses` for fields that don't need them.

## v0.53.1 — Files that call each other are checked once

- **Files that call each other twice a level** no longer take time that doubles with every level. Two kinds of check
  followed each way through them on its own: what a job needs (WG002 and WG003, with `--fix`) and where the outputs of
  local actions and called workflows come from (WG004 and WG007). 14 levels of local actions took 8 to 10 s and take
  0.1 s; 40 levels never finished. The findings are the same.

## v0.53.0 — Releases split over files

WG011 (a release built from the Actions cache) looked at the jobs of one file. Many releases aren't in one file: a local
action sets up the tools, `build.yml` builds, `release.yml` publishes. Now WG011 follows them:

```
release.yml:14:11: WG011 [low] actions/setup-node (in ./.github/workflows/build.yml) restores a cache and job 'release'
publishes this job's artifacts with 'softprops/action-gh-release': ...
```

- **Local actions** are read in place of the step that uses them, nested ones too: a cache, a publish, an upload or a
  download in there counts.
- **Called workflows** are read in place of the job that calls them. The finding is in the file that puts the two halves
  together; when both are in the called workflow, it is there only.
- **Inputs decide.** `cache: ${{ inputs.cache }}` and `if: inputs.publish` have the value the caller passes, or the
  default. An action that is told `cache: "false"` is no longer reported.
- **`cache-mode: none`** on a calling job or workflow holds for the workflow it calls.
- **Artifact names with an expression** are compared by the text around it: `test-results-${{ matrix.os }}` is no longer
  taken for something `pattern: dist-*` could download.

A baseline may need `--write-baseline` again: there are new findings, and a few old ones name another action or are gone.

## v0.52.0 — Which `permissions:` a job needs

WG002 used to say that `permissions:` is missing and to suggest `contents: read`, which breaks a job that comments on an
issue or publishes a release. Now it says what each job needs, and `--fix` writes it:

```
ci.yml:4:1: WG002 [medium] no 'permissions:' at the top or in job(s) test, release; ... From their steps: 'test' needs
contents: read; 'release' needs contents: write (softprops/action-gh-release)
```

- It follows the `GITHUB_TOKEN` through a job: into the inputs of about 230 widely used actions, the calls of
  `actions/github-script` (looked up in GitHub's own table of permissions), `gh` and `curl` commands, `git push` with the
  checkout's credentials, local actions, called workflows and `require`d scripts.
- With the token in reach, every command has to be a known one. With only git's credentials in reach, scripts are read, and
  where another program of the project runs, no file of the repository may push. What isn't understood is said, with its
  line, and then nothing is written: a wrong guess would break the workflow.
- WG003 (`write-all`) gets the same advice and fix.
- With the permissions in place, the same `--fix` can also repair checkouts (WG006) that it had to leave alone.

`--fix` changes more than before; `--fix --ignore WG002,WG003` leaves permissions as they are. Findings stay the same to a
baseline and to code scanning: the advice is not part of what they are recognised by.

## v0.51.0 — `--fix` repairs scripts and checkouts

`--fix` could only pin actions. Now it also repairs the findings that have a mechanical fix:

- **WG004 and WG008.** The `${{ }}` moves from the script to the step's `env:`, and the script reads the
  variable, with the quotes its place needs: `"v${{ x }}a"` becomes `"v${X}a"`, `'{"t": "${{ x }}"}'` becomes
  `'{"t": "'"$X"'"}'`. For bash and sh in `run:`, and for `actions/github-script`.
- **WG006.** `persist-credentials: false`, if the job's token can't write to the repository and no step
  in sight needs it for git.
- **`--diff`** prints the changes, writes nothing, and exits with 1 if there are any.

What isn't certain stays, with the reason: a value that could still run as code (`eval`, `ssh`, `bash -c`,
`sed`, a calculation, a script written to a file), one that is kept in a variable or a file while the
script runs text it puts together, one that may be several arguments, PowerShell, a token a step may need.

`--ignore A --ignore B` now ignores both; the last one used to win.

`--fix` changes more than before. For pins only: `--fix --ignore WG004,WG006,WG008`.

## v0.50.0 — One bad file no longer stops the check, and `--explain` (2026-12-24)

### One bad file no longer stops the check

These ended the run with a traceback, so one workflow in a pull request could keep the others from
being checked. The run did fail, but without a finding:

- Half a character in a value (`"\ud800"`) in the text, `sarif` and `github` formats, and any character
  the console's encoding doesn't have (cp1250, cp1252). It is now printed as an escape.
- An alias inside its own anchor, `"\UFFFFFFFF"`, a huge `%YAML` version, and very deep nesting of
  lists or of an `if:`. Aliases that double on each line kept the run busy without end.
- Jobs that need each other in layers (`issue_comment` workflows): 14 of them took 8 seconds and each
  further one about twice as long. 100 now take a second.
- With `--fix`, a file that can't be written.

Such a file is now reported as an error, the others are checked, and the exit code is 2. A bug in a
rule costs one file too, not the whole run.

Line breaks and other control characters in a value are escaped in the text format, so a value can't
fake a finding or start a workflow command in the log.

### `--explain`

- `workflow-guard --explain WG004` prints what the rule finds, a workflow it reports, the same one
  fixed, and how to accept a finding. The rule's name works too; without an id it lists the rules.
- The README's rule table is now one line per rule, from the same source, with the details below it.

## v0.49.0 — A baseline for older repositories, and WG011: releases built from a cache (2026-12-24)

### Baseline: report only what's new

```bash
workflow-guard --write-baseline     # saves today's findings, .github/workflow-guard-baseline.json
```

- With `--baseline FILE`, `baseline:` in the settings file or the action's new `baseline` input,
  the findings in that file are no longer reported and don't fail the check. New ones do.
- Findings are recognised by file, rule, severity and message, so moved lines don't bring them
  back. One that gets more severe is new, and so is one that covers another secret or job.
- The run says when findings of the baseline are gone. Writing it again removes them, and keeps the
  entries for files, rules and severities the run didn't look at.
- The JSON report has a `baselined` count when a baseline is used.

### WG011 cache-poisoning

- Low: a job restores the Actions cache and then publishes a package, a release or an image, or
  another job publishes its artifacts. Any run on the default branch can leave files in that cache.
  `cache-mode: none` on the job (or no cache in that step) fixes it.
- Medium, or high when the job checks out the outsider's code: `cache-mode: write` or `write-only`
  on a job anyone can start with `pull_request_target`, `issue_comment`, `workflow_run`, `issues`,
  `discussion`, `discussion_comment`, `commit_comment`, `watch` or `fork`. GitHub's default there is a read-only cache.
- `if:` conditions and inputs with `${{ }}` are evaluated for the runs the workflow can have, so a
  cache that is only used outside releases isn't reported.

With the default `--fail-on low` the new rule can fail a check that passed before: accept the
findings with a baseline, or skip the rule with `ignore: [WG011]`.

## v0.48.0 — WG010: `switch` and `for await` in github-script checks (2026-12-23)

### Checks written with `switch` are followed

```js
switch (data.permission) {
  case 'admin':
  case 'write':
    break
  default:
    core.setFailed('no')
}
```

- Such a check was judged by its text: any `core.setFailed` in it counted as a guard, also when
  the case for `read` let the commenter through. Now the cases are compared one after the other,
  fall through until a `break`, and share one scope. A function statement directly in a `case`
  still makes the script unknown.
- `for await (const page of github.paginate.iterator(...))` is followed like any loop over an
  unknown list, and may throw in every round.
- The random scripts compared with Node have both.

### Fixed

- Octokit calls that give no promise (`github.paginate.iterator(...)`,
  `github.rest.issues.get.endpoint(...)`, `github.request.defaults(...)`) were taken for one. A
  script that read a property of the result could be said to always fail, and WG010 then said
  nothing.
- A script that copies a list into itself in a loop (`b = [...b, b]`) could fill the memory and
  stall the linter. Values are now compared without writing them out, and the work budget counts
  every value looked at.

## v0.47.0 — WG010: a github-script check is no longer taken to stop everyone when it may not (2026-12-23)

### A check that may let a stranger through is reported

The evaluator of github-script checks could conclude that a step always fails for someone who
can't write when it doesn't, and then WG010 said nothing about a real hole. Closed:

```js
let ok = false
await core.group('check', async () => { ok = true })
if (!ok) core.setFailed('no')
```

- A function given to a call that isn't followed (`retry(async () => {...})`,
  `exec.exec(..., { listeners })`, `list.reduce(...)`) was taken as never called. What it writes
  is now unknown from there on, and so is an object such a call is given. `core.group` is
  followed: its function runs.
- Reading a name nothing declares, also one whose block has ended, may throw (`try { zz }
  catch { ok = true }`).
- A `Map` or `Set` changed under another name (`const n = m; n.set(...)`) or in an object.
- An object read before a later part of the same expression writes it (`[o, (o.x = 1, 2)]`).
- A callback on an unknown list runs any number of times (before: at most once), and `some`,
  `every`, `find` and `findIndex` stop at the answer.
- An object or a function read with an unknown key (`o[key].ok = true`, `handlers[key]()`).

### The evaluator is tested against Node

`scripts/differential.py` makes random scripts, runs them in Node and in the evaluator and shows
where the evaluator says "fails" and Node passes, or where the outputs differ. A short run is part
of the tests. What it found, and what reading the code next to it found, is fixed:

- An `async` function called without `await` gives a promise, which is true: a check like
  `if (!isAllowed(user))` that forgot the `await` never stops anyone, and is reported now. What
  such a function does after its first `await` happens later.
- `process.exit(0)` and `process.exitCode = 0` after `core.setFailed` pass the step.
- Reading a property of something that may be undefined may throw, and so does a method the value
  doesn't have.
- Two paths that differ only in which names see the same object were taken as one.
- `a?.b.c` ends as a whole where `a` is undefined.
- `core` and its functions under another name (`const { setOutput } = core`).
- The `result` output is what the script returns, also when the script set `result` itself
  (github-script writes it last).
- Of the permission API's answer only the permission is known; any other field (`r.status`,
  `data.user.type`) read as undefined, so a script that fails without it looked like a check.
- `process.exitCode = 0` in a callback or an exit handler may pass the step, whatever failed.
- A promise that may never settle (`new Promise(ok => { if (!allowed) return; ok() })`) may end the
  script there, and the step passes.
- `nowhere(x = 1)` and `o.a.b(x = 1)` throw before the arguments run.
- `'1' == 1`, `'abc'[0]`, `o[1]`, `includes(x, from)`, `JSON.stringify` with more arguments or
  text that isn't ASCII, and the like.

Also followed now: `||=`, `&&=`, `??=`, `+=`, `-=` and `*=`, `typeof`, `-` and `*`, and spread of a
known list (`[...list]`, `f(...args)`), `delete`, `clear` and `size` of a Map or Set, `f().x = v`,
and a `Set` of two people who may be the same one. A script that takes too long to follow is given
up on.

### One script can't stop the others from being checked

A script nested very deep, or with a number like `0xfff...` too large for a float, ended
workflow-guard with a traceback and no findings at all. Such a script is given up on now, like one
that takes too long; a bug in the evaluator costs that step only.

### Regular expressions in callbacks

`lines.filter(l => /^\s*-/.test(l))` was read as a division, and the whole script was given up on.
A regex after `=>`, a comparison or an operator is read as one now.

## v0.46.0 — WG010: functions see the names where they were written in github-script checks (2026-12-22)

### A helper is followed wherever it's called from

The evaluator of github-script checks ran a function with the names of the place it was called
from. When a block there hid a name the function uses, the script wasn't followed at all, and a
function returned by another one lost what it had kept:

```js
const { data } = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
const oneOf = levels => level => levels.includes(level)
const canWrite = oneOf(['admin', 'write'])
if (!canWrite(data.permission)) core.setFailed('no')
```

`levels` was gone when `canWrite` ran, so this check, which stops everyone who can't write, was
reported as letting a stranger through.

Now a function sees the names in sight where it was written, as in JavaScript. A block, a
parameter or a loop that reuses a name at the call changes nothing; each call and each round of
a loop has names of its own, and a function that outlives them keeps them. The functions of a
`require`d file share the file's names, and what they write there stays for the next call
(before, it was lost after each one). A function expression sees its own name.

Also followed now:

- A write whose value writes the same object (`state.level = await ask()`, where `ask` sets
  `state.asked`): both writes stay. Before, the outer one was lost. `a.push(a.pop())` too.
- Writing a `const`, or using a `let`/`const` before its declaration ran, throws.
- `var x` without a value leaves `x` as it is, and a `var` is `undefined` before it's set.
- A method of what a call gives (`make().run()`): the call and the method run. Before, neither
  did, and what they change was missed.

Not followed (the step's text decides): a function statement in a block with the name of a
parameter or a `const`/`let` around it, an export written after its file loaded, and a required
file whose loading changes another one's state or depends on state changed since.

On the corpus of 654 public workflow files the findings are the same as v0.45.0. Two of the
2,028 github-script steps in it that were given up on ("too many paths") are now followed:
names nothing can reach any more are dropped, so more paths turn out equal.

## v0.45.0 — WG010: array writes and `delete` in github-script checks (2026-12-21)

### A check that collects what's wrong in an array is followed

The evaluator of github-script checks didn't follow `push`: the array stayed as it was. A
common way to write a check, collecting the reasons to stop and failing when there are any,
was reported as letting a stranger through:

```js
const { data } = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
const problems = []
if (data.permission !== 'admin') problems.push(`${context.actor} is not an admin`)
if (problems.length > 0) core.setFailed(problems.join('\n'))
```

`problems` stayed empty, so the last line never failed the step: a finding that isn't there.
`delete checks.ok` had the same hole (the property stayed), and `allowed[0] = true` made the
whole array unknown.

Now an array of the script's own reached from a name (`problems`, `state.reasons`) changes
with `push` and `unshift` (which give the new length) and `pop` and `shift` (which give the
element they take out, `undefined` on an empty array). `a[i] = v` for an index inside the
array or right after its end is followed, and `delete o.x` / `delete o['x']` takes the key out
of a plain object of the script (and is `true`). These use the same copy-on-write check as a
write to an object's property: when the array or object may be seen through something else
(another name, a parameter, another array or object, a Map or Set, a promise), every name that
can see it becomes unknown instead of keeping the old value.

`splice`, `sort`, `reverse`, `fill`, `copyWithin`, `Object.assign(target, ...)`, a write past
the end of an array or to its `length`, `delete` on an array's element or on `context`, and
spread arguments (`a.push(...items)`) aren't followed: the names that see what they change
become unknown. Before, most of them left those names as they were. `delete` of a plain name
makes the script unknown.

On a new corpus of 654 public workflow files (589 repositories, found by GitHub code search;
the three older corpora were gone) the output is the same as v0.44.0.

## v0.44.0 — WG010: `let`, `const` and `catch` names belong to their block in github-script checks (2026-12-16)

### A name declared inside a block no longer changes the one outside

The evaluator of github-script checks treated every `const` and `let` as if it were a `var`
of the whole script: a name declared inside a block (`{ }`, an `if` branch, a loop body,
`try`/`catch`/`finally`) or in a loop's head replaced the outer name of the same spelling for
the rest of the script, and the `e` of `catch (e)` outlived its handler. A check like this one
looked as if a stranger could get through:

```js
let ok = false
const { data } = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
if (data.permission === 'admin') ok = true
for (const ok of [true]) core.info(`${ok}`)
if (!ok) core.setFailed('no')
```

The loop's own `ok` leaked out, so the last line saw `true` and the step was reported as
passing for a stranger, though it fails for every non-admin. The reverse, an inner
`let allowed = false` hiding a check's real answer, could make a check look stricter than it
is.

Now `const`/`let` declared directly in a block are that block's own: the outer name is out of
the way while the block runs (before its declaration the inner name isn't the outer one, as in
JavaScript, which throws there) and comes back however the block ends: falling through,
`break`, `continue`, `return` or a throw caught outside. A name declared only inside a block is
gone after it. `for (let i ...)` and `for (const x of ...)` scope their names to the loop, and
`catch (e)` scopes `e` to the handler. `var` and function statements still belong to the whole
function, and a plain assignment inside a block still changes the outer name. An outer object
hidden by an inner name is still seen by a write through another name for it, so sharing
stays as exact as in v0.43.0.

Functions still run with the names of the place they're called from. A function written
outside a block and called inside it while the block hides a name the function uses would see
the block's name, so such a script isn't followed (the step's text decides) instead of being
decided wrong.

On the three corpora the output is the same as v0.43.0.

## v0.43.0 — WG010: promises kept by an assignment in github-script checks (2026-12-12)

### A promise assigned to a name is followed like one declared with it

Since v0.41.0 a permission check that starts the API call first and handles its promise later
(`const p = github.rest.repos.getCollaboratorPermissionLevel(...)`, then `await p.catch(...)`)
is followed. The same check written with the name declared first and assigned later was not:

```js
let p
p = github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
const r = await p.catch(() => null)
if (r) core.setFailed('answered')
```

The evaluator took the assignment as awaited where it stood, so the 404 a stranger gets was
thrown there and the step looked as if it failed for them, though the `null` lets them through:
a missed finding. Now `p = <promise>` keeps the promise in `p` exactly as `const p = <promise>`
does: `await p`, `p.then`/`.catch`/`.finally`, `Promise.all([p, q])`,
`Promise.allSettled([p])` and `return p` decide as the call written in place, and the 404's
`status` reaches `catch (e)` through the name. That holds in a branch, a loop, or a function
that assigns a `let` outside it, and for the assignment used as a value
(`await (p = github.rest...()).catch(...)`). `p = p.catch(...)` (or `.then`/`.finally`) keeps
the handled outcome.

Only `=` keeps a promise (not `+=`-style operators or a pattern), in a plain name or in an
object's property (below).

### Writes to an object's property are followed

A write to a property made the whole object unknown, so a check that keeps its answer in an
object of its own went both ways and was reported even when it stops the stranger:

```js
const result = { allowed: false }
try {
  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
  result.allowed = ['admin', 'write'].includes(data.permission)
} catch (e) {
  core.warning(e.message)
}
if (!result.allowed) core.setFailed('no')
```

Now `o.x = v`, `o['x'] = v` (a key known to be a string) and `o.a.b = v` (when `o.a` is a
known object) change that property and leave the others known, in a branch, a loop, a callback
or a function that writes an object outside it. `state.p = github.rest...()` keeps the promise
in the property as `p = ...` does in a name (`await state.p`, `state.p.catch(...)`,
`Promise.allSettled([state.p])`). As in JavaScript the key comes before the value, and a
property of `undefined` or `null` throws.

JavaScript objects are shared by reference, so a write is followed only when nothing else can
see the object. When another name, a parameter, an array, another object, a Map or Set, a
promise or a required file's functions hold it too, or the key isn't a known string, or it is
`__proto__`, every name that can see the object becomes unknown. Before, only the name written
through did, and the others kept the old value: `const b = a; b.ok = true; if (!a.ok)
core.setFailed(...)` looked as if it failed, a missed finding. A write to an array's element
isn't followed either (every name that sees the array becomes unknown). A write to `context`,
`github`, `core`, `process.env` or a spread of `context` makes that name unknown, as before.

None of the 35 github-script steps in the three corpora that ask the permission API writes its
answer into an object. On the three corpora the output is the same as v0.42.0.

### `while`, `for (init; test; update)` and `++` are followed

A github-script step with a `while` loop, a classic `for` loop or `++`/`--` anywhere was not
followed at all: the evaluator gave up and the step's text decided. A retry loop around the
permission call is a common shape:

```js
let r = null
for (let attempt = 1; attempt <= 3; attempt++) {
  try {
    r = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
    break
  } catch (e) {
    if (e.status === 404) break
  }
}
if (!r || !['admin', 'write'].includes(r.data.permission)) core.setFailed('no')
```

Now `while (test)` and `for (init; test; update)` (each part optional) run round after round:
a path leaves the loop where the test may be false and runs the body, then the update, where
it may be true, until no new state turns up. `break` and `continue` work (`continue` runs the
update). Known values run exactly, so `for (let i = 0; i < 3; i++)` runs three times. A name
that takes more than 8 values in a loop, like the counter of a long loop or of one whose test
isn't known, becomes unknown, which lets the loop settle; the same widening replaces the old
limit of 8 rounds for `for...of` over an unknown list, which gave up on a loop that counts.

`x++`, `x--`, `++x` and `--x` on a name or a property of an object of the script write the
number one up or down; postfix gives the old number, prefix the new one, and `null`, `undefined`
and booleans become numbers as in JavaScript. `<`, `<=`, `>` and `>=` compare two numbers, or
two strings by UTF-16 code units; anything else stays unknown. `do...while`, `for...in` and
`++` on a computed key (`o[f()]++`) still make the script unknown.

In the three corpora 439 of 446 github-script steps are now followed (434 before); the output
is the same as before.

## v0.42.0 — WG010: github-script checks in a file of the repository (2026-12-11)

### A check that `require`s a script of the repository is followed

github-script's documentation suggests keeping longer scripts in the repository:

```js
const check = require('./.github/scripts/check-user-permission.js')
await check({ github, context, core })
```

The JavaScript evaluator took that `require` for an unknown call, so the permission check in
the file was never seen: the step didn't count as a check, and every job behind it was
reported. Now:

- `require('./...')` (with `.js` added when the path has none) and
  `` require(`${process.env.GITHUB_WORKSPACE}/...`) `` read the file from the repository being
  checked; its top level runs with its own `module` and `exports`;
- `module.exports = fn`, `module.exports = { check }`, `exports.check = fn` and
  `module.exports.check = fn` are what `require` gives; `lib.check(...)` and
  `require('./x.js')(...)` call the function;
- a function of the file sees the file's own names (a helper, a list of allowed roles) and
  `require`s from the file's folder; the file's names never reach the workflow's script;
- `github` passed as a parameter (`async ({ github }) => ...`) is still the API, so a promise
  kept in a name inside the file is followed as in the workflow's script.

Only files inside the repository are read (no `..` out of it, no link out of it, at most
256 kB). A missing file, a package or a path built at run time stays an unknown call. When a
script isn't followed, the guess from its text uses only the step's own text.

On the two comment workflows of a public repository that keep their permission check in
`.github/scripts/*/check-user-permission.js`, the three WG010 findings (jobs gated on the
check's `should_run == 'true'` output) are gone.

## v0.41.0 — WG010: promises kept in a name in github-script checks (2026-12-06)

### A call started first and awaited later is followed

A github-script check can start the permission call and handle its promise later:

```js
const perm = github.rest.repos.getCollaboratorPermissionLevel({
  ...context.repo,
  username: context.actor,
})
const issue = github.rest.issues.get({ ...context.repo, issue_number: context.issue.number })
const [{ data }] = await Promise.all([perm, issue])
if (data.permission !== 'admin') core.setFailed('no')
```

The JavaScript evaluator took every call as awaited where it stood, so the 404 a
non-collaborator gets was thrown at `const perm = ...`. A check like
`const r = await perm.catch(() => null)` then looked as if it stopped the stranger even
where the `null` let them through: the step was taken for one that fails, and the job behind
it wasn't reported. Now:

- `const p = <promise>` (a `github` API call, `Promise.resolve`/`reject`/`all`/`allSettled`,
  a `.then`/`.catch`/`.finally` chain, a call to an `async` function of the script) keeps the
  promise: it is fulfilled or rejected on each path, and the 404's reason goes with it;
- `await p` gives its value or throws its reason, every time it's awaited;
  `p.then`/`.catch`/`.finally`, `Promise.allSettled([p])` and `Promise.all([p, q])` (the
  values in order, or the rejection; with two different reasons, an unknown one) handle it,
  and a handler that returns a kept promise passes on its outcome;
- a call written inside `Promise.all([...])` that rejects now rejects the whole, so
  `Promise.all([...]).catch(...)` sees the 404 (it used to be thrown where the call stood);
- `return p` at the top: github-script awaits it, so a rejection fails the step;
- without `await` a promise is an object like any other (`p.data` is `undefined`).

A kept promise that rejects and is never handled isn't taken as failing the step; other
calls (`require('fs')`, `exec.exec(...)`) stay values.

## v0.40.0 — WG010: what `catch` gets in github-script checks (2026-12-05)

### A check that reads the 404 is followed

A github-script permission check often tells the 404 a non-collaborator gets apart from other
errors:

```js
try {
  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({
    ...context.repo,
    username: context.actor,
  })
  if (data.permission !== 'admin') core.setFailed('no')
} catch (error) {
  if (error.status === 404) core.setFailed('not a collaborator')
  else core.warning(`could not check: ${error.message}`)
}
```

The JavaScript evaluator gave `catch` an unknown error, so `error.status === 404` went both
ways, the `else` let the stranger through and the step was taken for one that may not stop
them. Now what is thrown travels with the path that throws it:

- `getCollaboratorPermissionLevel` about the commenter throws an error with `status` and
  `response.status` 404 (its message isn't known); any other call throws something unknown;
- `throw x` and `Promise.reject(x)` throw `x`;
- `catch (e)`, `.catch(e => ...)`, `.then(ok, fail)` and `Promise.allSettled`'s `reason` get
  it; a handler that isn't there and `finally` pass it on;
- once caught it's gone: a later throw that doesn't say what it throws is unknown, never an
  earlier error.

A check that only throws other errors again (`if (e.status !== 404) throw e`) swallows the
stranger's 404 and is still reported.

## v0.39.0 — WG010: `.catch()`, `.then()` and `Promise.allSettled` in github-script checks (2026-11-30)

### A 404 swallowed by `.catch()` no longer counts as a throw

A github-script permission check often turns the 404 a non-collaborator gets into a value:

```js
const res = await github.rest.repos
  .getCollaboratorPermissionLevel({ ...context.repo, username: context.actor })
  .catch(() => null)
if (!res || !['admin', 'write'].includes(res.data.permission)) core.setFailed('not allowed')
```

The JavaScript evaluator didn't follow promise handlers: it didn't even look at the call
before `.catch`, so the answer was unknown, the check went both ways and the step was taken
for one that may let a stranger through. Now:

- `.then(ok, fail)`, `.catch(fail)` and `.finally(fn)` run their handler on the outcome (a
  rejection's reason is unknown), chained in any order; what a handler throws rejects the next
  promise; a handler that isn't a function passes the outcome on, an unknown one may throw;
- `Promise.allSettled([...])` never rejects: each element is `{ status: 'fulfilled', value }` or
  `{ status: 'rejected', reason }`;
- `Promise.resolve(x)` is `x` and `Promise.reject(x)` rejects.

What rejects and what throws follows JavaScript: an API call (or any call the evaluator doesn't
know), `Promise.reject` and a call to an `async` function reject where they would throw; a throw
in their arguments, in a function that isn't `async` or in `Object.keys(null)` comes before the
promise, so `.catch()` doesn't see it. An awaited rejection, or one left unhandled, still throws.

On the public workflows no permission check uses these yet, so no finding changed.

## v0.38.0 — WG010: array patterns in github-script checks (2026-11-25)

### `const [a, b] = ...` and other patterns are followed

A github-script permission check that asks two things at once takes the answers apart by
position:

```js
const [perm, issue] = await Promise.all([
  github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: context.actor }),
  github.rest.issues.get({ ...context.repo, issue_number: context.issue.number }),
])
if (!['admin', 'write'].includes(perm.data.permission)) core.setFailed('not allowed')
```

The JavaScript evaluator gave up on array patterns, and the step was judged from its text. Now
it follows them wherever a name can be bound (`const`/`let`/`var`, parameters, `for...of`):

- array patterns with holes, defaults and a rest (`const [a, , b = 1, ...more] = list`), nested
  in each other and in object patterns, on lists, strings, `Map`s (`[key, value]` pairs) and
  `Set`s;
- object patterns with defaults, quoted keys and a rest (`{ data: { permission = 'none' } = {},
  ...others }`);
- parameter patterns and rest parameters (`([level, ok]) => ...`, `function f({ username },
  ...more)`); callbacks get the list as their third argument;
- `Promise.all([...])` is the list of answers (a call in it that may throw still may), and
  `Object.keys`/`values`/`entries` of a known object.

Where JavaScript throws, so does the evaluator: a pattern on `undefined` or `null`, an array
pattern or `for...of` on something that isn't iterable. A default that may throw or change
something isn't followed (the text decides).

On the public workflows, all 31 github-script permission checks are now decided (29 before).
The two new ones return early for comments and only check other events, so no finding changed.

## v0.37.0 — WG010: gh wrappers and functions in `$(...)` (2026-11-21)

### What a function prints is followed

Bash permission checks often wrap `gh` in a retry helper or a small function:

```bash
gh_retry() {
  local n=0
  while true; do
    if gh "$@"; then return 0; fi
    n=$((n+1)); [ "$n" -ge 3 ] && return 1
    sleep $((n * 2))
  done
}
P=$(gh_retry api "repos/$GITHUB_REPOSITORY/collaborators/$COMMENTER/permission" --jq .permission)
case "$P" in admin|maintain|write) ;; *) exit 1 ;; esac
```

The bash evaluator didn't follow the call inside the function. Now `P=$(f ...)`, where `f` is a
function, runs `f` the way bash does, in a subshell: `set -e` isn't inherited, its variables
stay there, and what it writes to `$GITHUB_OUTPUT` comes back. What it prints becomes the value:

- `echo` (`-n` too) and `printf '%s'`; a login stays a login, none of the names written down;
- a permission call about the commenter prints `none` or `read` on a line; a failed one prints
  its error body (a 404's) or nothing, and a retried failure's body counts once, so retry loops
  settle;
- `gh "$@"` is the call the caller wrote, read with the caller's variables (a wrapper's own
  `local` can't change it), through any number of wrappers;
- output sent elsewhere (`>&2`, `> file`, `{ ...; } >&2`) prints nothing, `grep -q` and `sleep`
  print nothing, and anything else (`2>&1`, another command) prints something unknown.

`exit` inside `$(...)` isn't followed (the value is unknown, as before).

### Fixed: an assignment's status is its command substitution's

`if P=$(cmd); then exit 1; fi` was read as always taking the `then`: an assignment always
succeeded. Its status is now the command's (unknown unless followed; `$((...))` succeeds).

On the public workflows, 30 of the 40 bash permission scripts are now decided (29 before).
No finding changed.

## v0.36.0 — WG010: arrays in bash checks (2026-11-21)

### Arrays, `< <(...)` and `(( ))` are followed

Bash permission checks often keep the allowed roles in an array:

```bash
allowed=(admin maintain write)
perm=$(gh api "repos/$GITHUB_REPOSITORY/collaborators/$GITHUB_ACTOR/permission" --jq .permission)
for role in "${allowed[@]}"; do [ "$perm" = "$role" ] && exit 0; done
exit 1
```

The bash evaluator gave up on them. Now it follows:

- `a=(x y z)`, also over several lines and after `declare -a`/`local -a`, and `a+=(w)`;
- `"${a[@]}"` (each element, also one with spaces, in a `for`), `${a[*]}` (joined by spaces),
  `${a[N]}`, `${#a[@]}`, and `$a` (the first element);
- `mapfile`/`readarray` (an array whose elements are unknown);
- `<(cmd)` and `>(cmd)`, so `while read ...; done < <(gh api ...)` reads unknown lines;
- `(( expr ))`: its status is unknown, and an assignment in it (`n++`, `n += 2`) makes its
  variables unknown;
- `x+=text`, which used to leave `x` unchanged.

Associative arrays (`declare -A`, `([key]=value)`) still make the script unknown.

On the public workflows, 29 of the 40 bash permission scripts are now decided (24 before).
No finding changed.

## v0.35.0 — WG010: functions and callbacks in github-script (2026-11-21)

### Arrow functions, functions, `for...of`, Map and Set are followed

Most github-script checks that were still judged from their text used functions:

```js
const allowed = new Set(['admin', 'maintain', 'write'])
async function canRun(user) {
  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({ ...context.repo, username: user })
  return allowed.has(data.permission)
}
if (!(await canRun(context.actor))) core.setFailed('write access needed')
```

Now the JavaScript evaluator follows them:

- `function f(a, b = 1) {}`, `async function`, arrow functions with an expression or a block
  body, and immediately called ones `(() => {...})()`. A function runs where it's called; its
  parameters and declarations are its own, and changes to the caller's names stay. Function
  statements are hoisted.
- `.some`, `.every`, `.find`, `.findIndex`, `.filter`, `.map` and `.forEach` call their callback
  for each element of a known list. On an unknown list the callback may run once or not at all,
  and the result is unknown.
- `for (const x of list)` with `break` and `continue`: once per element of a known list, round
  after round on an unknown one until nothing new turns up.
- `new Map()`, `new Set([...])` with `has`, `get`, `set` and `add`. A cache keyed by the
  commenter's login stays sound: two strangers' logins may be the same.
- `\u0041`, `\x41` and `\u{41}` escapes in strings.

On the public workflows, 27 of 31 github-script permission checks are now decided (19 before).
One cached check (`new Map()` in front of the API) was briefly misread as only reporting and
is now a check again; no finding changed.

## v0.34.0 — WG005 and WG009: why a guard doesn't hold (2026-11-21)

### The message names the weak guard

v0.33.0 made WG005 and WG009 skip steps that a fork can't reach. When there is a guard that
doesn't hold, the message now says why, as WG010 does:

```
wf.yml:21:9: WG005 [high] checks out the pull request's code under 'pull_request_target', which
runs with secrets and a write token (the job's 'if:' checks a label, which stays on the pull
request when the fork pushes new commits); a fork's PR can then run its own code
```

- `author_association != 'NONE'` and other deny-lists: who they still let in.
- A label (`github.event.pull_request.labels`, `github.event.label`): it stays on the pull
  request when the fork pushes new commits.
- `github.event.workflow_run.conclusion == 'success'` alone: it says how the triggering run
  ended, not whose code it ran.
- A check of the head repository or author that is still true for a fork
  (`head.repo.full_name != github.repository`, `workflow_run.event == 'pull_request'`).
- `always()` (or `!cancelled()`...) that runs the job, or a job it needs, past a guard job.

The step's, the job's and the needed jobs' `if:` are looked at, nearest first. On the public
`pull_request_target`/`workflow_run` workflows, 76 of the 145 findings get a note; the number
of findings doesn't change.

## v0.33.0 — WG005 and WG009: guards against forks (2026-11-21)

### An `if:` that keeps forks out guards the checkout

WG005 (`pull_request_target`) and WG009 (`workflow_run`) didn't read `if:`. A checkout of the
pull request's code was high even in a job that only runs for the repository's own branches:

```yaml
jobs:
  preview:
    if: github.event.pull_request.head.repo.full_name == github.repository
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
```

Now the step's, the job's and the needed jobs' `if:` are evaluated for a fork (the same
evaluator as WG010's, with the fork as the stranger). A guard is anything that is false for a
fork's pull request or run:

- the head repository: `head.repo.full_name == github.repository`, `!head.repo.fork`,
  `head.repo.owner.login == github.repository_owner`, and for `workflow_run`
  `head_repository.full_name == github.repository`;
- the author: `contains(fromJSON('["OWNER","MEMBER","COLLABORATOR"]'),
  github.event.pull_request.author_association)`, `github.actor == 'renovate[bot]'`;
- the trigger: `github.event_name == 'push'` in a workflow with more triggers, and
  `github.event.workflow_run.event == 'push'` (a fork's run is a `pull_request` run).

A deny-list (`author_association != 'NONE'`), a label check (the label stays when the fork
pushes again) or `workflow_run.conclusion == 'success'` is no guard. A job that needs a guard job
is guarded unless its own `if:` runs it anyway (`always()`, `!cancelled()`). The low reminder
for `pull_request_target` goes when every job keeps forks out.

On 141 public `pull_request_target` and `workflow_run` workflows: 182 findings -> 145, with
nothing new but one reminder (in a workflow whose only checkout is now guarded).

### `github.repository_owner` for comments

For WG010 too, `github.repository_owner` and `github.repository` are the repository's own
names: `github.actor == github.repository_owner` keeps a commenter who isn't the owner out.

## v0.32.0 — WG010: github-script checks run on paper (2026-11-21)

### `actions/github-script` is followed, not guessed

A github-script that asked the permission API counted as a check whenever `core.setFailed`,
`throw` or `process.exit(1)` appeared anywhere in it. That holds for a script that fails only when
the API call itself fails:

```js
try {
  const { data } = await github.rest.repos.getCollaboratorPermissionLevel({
    ...context.repo, username: context.actor })
  core.setOutput('level', data.permission)
} catch (e) {
  core.setFailed(e.message)
}
```

Now such a script runs on paper (a small JavaScript evaluator, `jscript.py`) for a commenter who
can't write. The API about them answers `none` or `read`, or throws a 404 (into `catch` if there
is one), and any other call may throw. The evaluator follows `const`/`let` with `{ data: {
permission } }` patterns, `if`/`else`, `return`, `throw`, `try`/`catch`/`finally`,
`core.setFailed`, `core.setOutput`, `process.exit`, `.includes()` and the usual operators. If
every path fails, the step is a check. Otherwise it only reports, and its outputs are what it
really writes, `level=none` or `level=read` here, so `if: steps.perm.outputs.level != 'none'`
is reported:

```
wf.yml:14:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 9 asks for the commenter's permission but doesn't fail on a no, and
this step's 'if:' is still true when it answers 'level=read'); ...
```

- `return x` is the `result` output: JSON by default (`return false` is the text `false`, which
  is true in an `if:`, so `if: ${{ !steps.x.outputs.result }}` is never true), or the plain text
  with `result-encoding: string`.
- A github-script that checks `author_association` or the login without the API, and fails for
  everyone who can't write, is a check too.
- Arrow functions, functions, loops and `switch` aren't followed: such a script is judged from
  its text, as before.

### Outputs of a step that doesn't run

A step whose `if:` keeps strangers out writes no outputs for them. So a job output that carries
one is empty (`ready: ${{ steps.ready.outputs.ready }}` after `if: steps.perm.outputs.ok ==
'true'`), and a dependent job's `if: needs.gate.outputs.ready == 'yes'` is false for a stranger.

On the public workflows, 19 of the 31 github-script permission checks are now run on paper:
17 as the text said, two only report (one returns early when the comment isn't its command,
one sets `authorized=false`, which the job after it checks through a step that doesn't run).
No finding changed.

## v0.31.0 — WG010: loops in bash checks (2026-11-21)

### `for`, `while` and `until` are followed

A permission script with a loop was judged from its text:

```bash
ok=no
for role in admin maintain write; do
  [ "$PERM" = "$role" ] && { ok=yes; break; }
done
[ "$ok" = yes ] || exit 1
```

Now the bash evaluator follows loops. `for x in a b c` runs its body once per word. Over words
it can't count (`$LIST`, `$(...)`, a glob, a value with spaces), and for `while`/`until`, the
body runs round after round from every state the last round left, until no new state turns up
(at most 8 rounds; a counter that never settles makes the script unknown). `break`,
`continue`, and `done < file` are followed too.

### Commands that set variables

Before, `read X` or `export X=...` left `X` as it was, so a later test of `X` could be decided
wrongly. Now `read` makes its variables unknown, `export`/`declare`/`readonly NAME=value`
assign, `unset` empties, `printf -v` makes unknown, and `IFS=, read -r a b` runs `read` (the
prefix only lasts for the command). `eval`, `source`, `shift`, `let` and `getopts` make the
script unknown.

### The permission step's own token

A step that asks for the commenter's permission needs a token for the API
(`GH_TOKEN: ${{ secrets.BOT_PAT }}`); it was reported as a job that uses secrets once it only
reported its answer. The check itself is no longer counted, only the steps it guards.

On the public workflows, 24 of 40 permission scripts are now decided (21 before); 2 findings
went away (a permission step that holds its own token), none was added.

## v0.30.0 — WG010: scripts that report to $GITHUB_OUTPUT (2026-11-21)

### A script that writes its check to `$GITHUB_OUTPUT` is read like an action that reports

Some workflows check the commenter in a script and pass the result on:

```yaml
- id: trust
  run: |
    case "${{ github.event.comment.author_association }}" in
      OWNER|MEMBER|COLLABORATOR) echo "trusted=true" >> "$GITHUB_OUTPUT" ;;
      *) echo "trusted=false" >> "$GITHUB_OUTPUT" ;;
    esac
- if: steps.trust.outputs.trusted != 'true'
  run: exit 1
- if: steps.trust.outputs.trusted == 'true'
  env:
    GH_TOKEN: ${{ secrets.DISPATCH_TOKEN }}
  run: gh workflow run ...
```

WG010 didn't know what such a script writes, so the job was reported. Now the bash evaluator
follows `echo "name=value" >> "$GITHUB_OUTPUT"` (also `printf`, and `echo` in a
`{ ...; } >> "$GITHUB_OUTPUT"` group) on every path where the script succeeds. A script that
looks at who commented and writes something is a step that only reports, and an `if:` on its
outputs is evaluated with what it writes for a stranger (`trusted=false` here). The message names
those outputs:

```
wf.yml:14:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 9 looks at who commented but doesn't fail on a no, and this step's
'if:' is still true when it answers 'trusted=false'); ...
```

- Any other way of writing to `$GITHUB_OUTPUT` (`tee`, a copy in a variable, a multiline value)
  makes the outputs unknown, so the step is no check.
- A script that asks the permission API but writes an output the evaluator can't work out
  (`ok=$(...)`) keeps the earlier answers (empty, `false`, `none`, `read`).

### `a || b` as a value

With `a` unknown and `b` truthy, `a || b` is truthy, but its value may be `a`. It was taken as
`true` everywhere, so `EVENT: ${{ steps.replay.outputs.event || github.event_name }}` became the
text `true`. Now that is unknown wherever the value matters (a comparison, a function argument,
`env:`, a job output); only as a condition it stays true.

On the public workflows, one more finding went away (a script like the one above); no other
finding changed.

## v0.29.0 — WG010: a check that may be skipped (2026-11-21)

### A permission check with its own `if:` covers only steps with the same condition

A step that fails unless the commenter may write covered every step after it, even when its own
`if:` could skip it:

```yaml
- uses: xt0rted/slash-command-action@v2
  if: contains(github.event.comment.body, '/test')
  with:
    command: test
- uses: actions/checkout@v4
  with:
    ref: refs/pull/${{ github.event.issue.number }}/head
```

A comment without `/test` skips the check, and the checkout still runs. Now such a check covers
only the later steps whose `if:` has the same condition (every part of it, joined by `&&`), and
the rest are reported:

```
wf.yml:13:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 9 fails unless the commenter may write, but its 'if:' may skip it,
and this step doesn't have the same condition); ...
```

- A check whose `if:` is true for every stranger (`github.event_name == 'issue_comment'`) still
  covers everything after it, and so does a later check that always runs.
- A job that needs the job with a check that may be skipped is covered only if its own `if:`
  has the check's condition, read through the needed job's outputs: `proceed: ${{
  steps.command.outputs.proceed }}` turns the check's `steps.command.outputs.proceed == 'true'`
  into `needs.authorize.outputs.proceed == 'true'`.
- A bash script check (v0.26.0) with an `if:` no longer has to always run; it follows the same
  rule.
- The `exit 1` step after an action that only reports (v0.25.0) is unchanged: its `if:` is about
  that answer, so it runs whenever it should.

## v0.28.0 — WG010: functions in bash checks (2026-11-20)

### Scripts with functions are run on paper too

A permission check is often written as a function:

```bash
check() {
  local perm
  perm=$(gh api "repos/$GITHUB_REPOSITORY/collaborators/$1/permission" --jq .permission)
  [[ "$perm" == admin || "$perm" == write ]]
}
check "$GITHUB_ACTOR" || { echo "::error::write access needed"; exit 1; }
```

The bash evaluator gave up on any function, so such a script was judged from its text. Now
functions (`name() { ...; }`, `function name { ...; }`) run where they're called: `$1`... come
from the call, `local` variables are put back afterwards, and `return` ends the function with
its status (the last command's without one). `{ ...; }` groups run in place, and redirections
after a compound command (`} >> "$GITHUB_OUTPUT"`) are skipped.

`set -e` follows bash: inside a function or group that is called in a condition, negated, or
before the last command of a `&&`/`||` list, a failing command doesn't end the script, so
`check || exit 1` depends on what `check` returns.

On the public workflows from v0.25.0, 21 of the 40 permission scripts are now decided (18
before). One more turns out to only report: it also lets the issue's author through on purpose.
No finding changed.

## v0.27.0 — WG010: permission API scripts run on paper (2026-11-20)

### A script that exits only when the API call fails is no check

A `run:` script that asked the permission API counted as a check whenever it had an `exit 1`
somewhere. But this one only exits when the call itself fails, and a no goes to an output:

```yaml
- run: |
    P=$(gh api "repos/$GITHUB_REPOSITORY/collaborators/$GITHUB_ACTOR/permission" --jq .permission || exit 1)
    echo "permission=$P" >> "$GITHUB_OUTPUT"
```

Now such a script is run on paper (`shell.py`): a stranger gets `none` or `read`, or the call
fails (a non-collaborator can get a 404), which ends the script under `bash -e` or takes the
`else` of `if P=$(...)`. `|| echo none` turns the failure into `none` (maybe after gh's error
text); without `--jq` the answer is JSON. `gh api ... | grep -q PATTERN` is followed too (`-E`,
`-i`, `-w`, `-x`, `-F`, basic regex `admin\|write`). The step fails on a no only if every path
exits; otherwise it only reports, and the steps that don't read its answer are reported:

```
wf.yml:12:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 9 asks for the commenter's permission but doesn't fail on a no, and
this step's 'if:' doesn't check its answer); ...
```

- Only when the user asked about is the commenter (`${{ github.actor }}`,
  `${{ github.event.comment.user.login }}`, `$GITHUB_ACTOR`, a step `env:` set from them).
- Scripts it can't follow (functions, loops, another user, another jq filter), PowerShell and
  github-scripts are still judged from their text, as before.
- On 40 permission API scripts in public workflows the evaluator decided 18: 17 as before, and
  one that only reports `trusted=false` (its dependent job reads that, so nothing new there).

## v0.26.0 — WG010: checks written in bash (2026-11-20)

### A `run:` script that exits for strangers is a check

Some workflows check who commented in a script instead of an `if:`:

```yaml
- run: |
    case "$ASSOC" in
      OWNER|MEMBER|COLLABORATOR) ;;
      *) echo "not allowed"; exit 1 ;;
    esac
  env:
    ASSOC: ${{ github.event.comment.author_association }}
```

WG010 now runs such a script on paper (a small bash evaluator, `shell.py`), once for each
association that can't write: `if`/`elif`/`else`, `case`, `&&`/`||`/`!`, `[ ]`, `test`,
`[[ ]]` (with `=~`), assignments, `exit` and `set -e`. If every path exits non-zero, the step
covers the steps after it, like a permission step that fails on a no. A test it can't decide
goes both ways, and loops, functions, subshells and heredocs make the script unknown.

A script that lets some through is named:

```
wf.yml:21:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the script at line 60 in job 'check', which it needs, looks at who commented but
still lets CONTRIBUTOR, FIRST_TIME_CONTRIBUTOR, FIRST_TIMER, MANNEQUIN and NONE in: ...); ...
```

- Only bash/sh steps (not `shell: pwsh`, not a Windows runner without `shell: bash`), and only
  when the step always runs for a stranger (no `if:`, or one that is true for them).
- Only the `env:` variables the script uses are looked at.
- `gh api "repos/.../collaborators/${{ github.event.comment.user.login }}/permission"` is now
  recognised as asking for the permission (the space inside `${{ }}` hid it).

## v0.25.0 — WG010 on public workflows: fewer false positives (2026-11-20)

### Checked against 148 public `issue_comment` workflows

WG010 ran on 148 public workflows found with GitHub code search
(`getCollaboratorPermissionLevel`, `check-user-permission`, `slash-command-action`,
`author_association` with `refs/pull`). It reported 100 findings. The changes below remove 77
of them; each kind was traced to a check WG010 didn't understand. 23 remain.

- **The event is known.** In a run started by a comment, `github.event_name` is
  `issue_comment`. Workflows with more triggers write
  `github.event_name == 'workflow_dispatch' || (github.event_name == 'issue_comment' && ...)`;
  that `if:` is now evaluated, and a job whose `if:` is never true for a comment
  (`github.event_name == 'push'`) isn't reported.
- **Exit on a reported no.** An action that only reports, followed by a step that fails
  whenever its `if:` lets it run, is a check for the steps after that step:

  ```yaml
  - uses: actions-cool/check-user-permission@v2
    id: perm
    with:
      require: write
  - if: steps.perm.outputs.require-result != 'true'
    run: exit 1
  ```

- **What an action answers.** `actions-cool/check-user-permission` always sets
  `user-permission`, and `require-result` when `require:` is given (its `src/main.js`), so
  only `false` (or `none`/`read`) is tried for those outputs, not an empty answer.
  `require-result == 'false'` then `exit 1` counts, and so does `!= 'false'`.
- **Every needed job at once.** `(needs.check.result == 'success' || needs.manual.result ==
  'success') && !cancelled()` is false when `check` fails for a stranger and `manual` only runs
  on `workflow_dispatch`; until now only one needed job's result was known at a time.
- **A failing check that also writes its answer.** A dependent job's `if:` on
  `needs.<job>.outputs` is evaluated for a permission step that fails on a no too, not only for
  one that reports.
- **Not a checkout.** A script that only saves a pull request's ref
  (`echo "REF=refs/pull/1/merge" >> $GITHUB_ENV`, `>> $GITHUB_OUTPUT`) isn't a checkout; a git
  command (`fetch`, `checkout`, `switch`, `pull`, `reset`, `worktree add`) or `gh pr checkout`
  on the same line as the ref is.

## v0.24.0 — WG010: a check that `always()` runs past (2026-11-20)

### A failed check stops only what doesn't run after a failure

A step that fails on a no, or a needed job that fails or is skipped for a stranger, used to
count as a check for everything after it. But GitHub only puts `success() &&` in front of an
`if:` that has no status function of its own. With `always()`, `failure()` or `!cancelled()`
the step or job runs anyway, after the check has said no:

```yaml
jobs:
  gate:
    steps:
      - uses: xt0rted/slash-command-action@v2
        with:
          command: test
  test:
    needs: gate
    if: ${{ !cancelled() }}
    steps:
      - run: gh pr checkout ${{ github.event.issue.number }} && npm test
```

Now that is reported, and the message names the function:

```
wf.yml:17:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (job 'gate', which it needs, fails for commenters who can't write, but this job's
'if:' uses cancelled(), so it runs anyway); ...
```

- The `if:` is evaluated with `success()` false, `failure()` true after a failure, `cancelled()`
  unknown, `always()` true and `needs.<job>.result` set to `failure` or `skipped`, so
  `always() && needs.gate.result == 'success'` and `${{ !failure() }}` after a failed check
  still count.
- The same within a job: a step with `if: always()` after a step that fails on a no is open
  again (a checkout is high, secrets are medium).
- A chain breaks where a job in the middle runs anyway: `test` needs `middle`, which has
  `if: always()` and needs a `gate` that keeps strangers out.

## v0.23.0 — WG010: a permission check that comes too late or lets a no through (2026-11-19)

### A permission step only covers the steps after it

A step that fails unless the commenter may write (`xt0rted/slash-command-action`,
`core.setFailed` in a github-script, `exit 1`...) used to count for the whole job. But the
steps before it have already run by the time it fails:

```yaml
- run: gh pr checkout ${{ github.event.issue.number }}
- uses: xt0rted/slash-command-action@v2
  with:
    command: deploy
```

Now it covers only the steps after it. A checkout or a secret before it is reported:

```
wf.yml:22:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 23 fails unless the commenter may write, but this step runs before
it); ...
```

In a job named in `needs:` the order doesn't matter: when that job fails, the jobs that need it
don't run.

### An `if:` on the answer has to keep a no out

A step that only reports the answer covered every step whose `if:` read it, whatever it did
with it. Now the `if:` is evaluated for each answer someone who can't write may get: nothing
(an output that wasn't set, or a misspelt name), `false`, `none` or `read`.

- Still a check: `steps.perm.outputs.require-result == 'true'`,
  `contains(fromJSON('["admin","write"]'), steps.perm.outputs.result)`, and
  `steps.perm.outcome == 'success'` for a step that would fail but has `continue-on-error`.
- Not a check any more: `steps.perm.outputs.require-result` alone (the text `false` is true in
  an `if:`), `!= 'false'` (an empty answer gets through: it fails open),
  `steps.perm.outcome == 'success'` for a step that never fails, and an answer check joined
  with `||` to the comment's text or `always()`.
- The same goes for a job's `if:` on `needs.<job>.outputs.<name>`: the output's own expression
  is worked out first, so `${{ steps.perm.outputs.require-result == 'true' }}` gives `false`.

```
wf.yml:13:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 9 asks for the commenter's permission but doesn't fail on a no, and
this step's 'if:' is still true when it answers nothing, 'none' or 'read'); ...
```

## v0.22.0 — WG010: weak checks of the commenter (2026-11-17)

### An `if:` that looks at who commented isn't always a check

Until now any mention of `github.event.comment.author_association` or `github.actor` in a
job's `if:` counted as a check of who commented. But a deny-list keeps almost no one out:

```yaml
if: github.event.comment.author_association != 'NONE'
```

lets in everyone with a merged pull request (`CONTRIBUTOR`) or an open one
(`FIRST_TIME_CONTRIBUTOR`), none of whom can write to the repository. Now the `if:` is
evaluated for every commenter who can't write, and only a condition that keeps all of them out
counts:

```
wf.yml:9:9: WG010 [high] checks out the pull request's code in a job that anyone who can
comment can start (...), without checking who commented (its 'if:' looks at who commented but
still lets CONTRIBUTOR, FIRST_TIME_CONTRIBUTOR, FIRST_TIMER and MANNEQUIN in: author_association
values of people who can't write to the repository); ...
```

- Still a check: `== 'OWNER' || == 'MEMBER'`, `contains(fromJSON('["OWNER","MEMBER"]'), ...)`,
  `github.actor == 'me'`, `contains(fromJSON(vars.MAINTAINERS), github.actor)`.
- Not a check any more: `!= 'NONE'`, `github.actor != 'renovate[bot]'`,
  `contains('alice,bob', github.actor)` (a new account can be called `ice`),
  `startsWith(github.actor, 'team-')`, and an allow-list joined with `||` to the comment's text.
- The same goes for a step's `if:` and for a check in a job named in `needs:`.

### A permission step only counts if it stops the job

A step that asks GitHub for the commenter's permission used to count as a check whatever it did
with the answer. But some only report it:

```yaml
- uses: actions-cool/check-user-permission@v2
  id: perm
  with:
    require: write          # sets outputs.require-result; doesn't fail without error-if-missing
- uses: actions/checkout@v4
  with:
    ref: refs/pull/${{ github.event.issue.number }}/head
```

Now a permission step is a check for the whole job only if it fails on a no
(`error-if-missing: true`, `core.setFailed` or `throw` in a github-script, `exit 1` or a
`| grep -q` in a script, and no `continue-on-error: true`). One that only reports the answer
covers the steps whose `if:` reads `steps.<id>...`, and the jobs whose `if:` reads it through
`needs.<job>.outputs`. The message says which step asked:

```
wf.yml:15:9: WG010 [high] checks out the pull request's code (...) without checking who
commented (the step at line 11 asks for the commenter's permission but doesn't fail on a no,
and this step's 'if:' doesn't check its answer); ...
```

A weak `if:` in a job named in `needs:` is now named too: "(the 'if:' of job 'gate', which it
needs, looks at who commented but still lets CONTRIBUTOR, ... in ...)".

## v0.21.0 — A settings file (2026-11-14)

### `.github/workflow-guard.yml`

The same options used to be repeated in three places: the workflow that runs the action, the
pre-commit configuration and the command line. Now they can live in one file:

```yaml
ignore: [WG006]
min-severity: low
fail-on: medium
script-inputs:
  - my-org/deploy:commands
```

- The command line and the pre-commit hook find it in the current folder or the nearest one
  above it, up to the repository root; the action reads it from the checked-out repository.
- Options given directly win (`--fail-on high` over `fail-on:`); `ignore` and `script-inputs`
  from both are combined.
- `--config FILE` / `--no-config`, and the action's new `config` input (`none` for no file).
- An unknown key, rule id or level is an error (exit 2) instead of a silently ignored setting:

```
workflow-guard: .github/workflow-guard.yml: unknown setting(s): fail_on; known: ignore,
min-severity, fail-on, script-inputs
```

### Action inputs

`fail-on` and `min-severity` now default to empty, which means "the settings file's level, else
`low`", so a level in the settings file isn't overridden by the input's default. Without a
settings file nothing changes.

Other rules' output is unchanged.

## v0.20.0 — WG010: comment commands (2026-11-14)

### New rule: WG010 comment-command

`issue_comment` runs with your repository's secrets and a write token, and anyone who can
comment starts it; on a public repository that is anyone with an account. A `/test` or
`/deploy` command therefore has to check who wrote the comment. WG010 reports jobs that don't:

- **high:** the job checks out the pull request: `ref: refs/pull/${{ github.event.issue.number }}/head`
  (or `/merge`), a ref taken from a step or job output, `gh pr checkout`, or
  `git fetch origin pull/N/head` in a script. The stranger's code then runs with your secrets.
- **medium:** the job uses secrets other than `GITHUB_TOKEN`.

These count as a check:
- `github.event.comment.author_association`, `github.actor`, `github.triggering_actor` or the
  commenter's login in the job's `if:` (in a step's `if:`, for that step);
- a step that checks the commenter's permission: `getCollaboratorPermissionLevel` in a
  github-script, `gh api .../collaborators/<user>/permission`, or an action such as
  `actions-cool/check-user-permission`, `xt0rted/slash-command-action` or
  `peter-evans/slash-command-dispatch`;
- such a check in a job this job `needs:`.

Matching the comment's text is not a check, and the message says so:

```
.github/workflows/pr-test.yml:12:9: WG010 [high] checks out the pull request's code in a job that
anyone who can comment can start ('issue_comment' runs with secrets and a write token), without
checking who commented (its 'if:' only looks at the comment's text, which anyone can write);
check github.event.comment.author_association (OWNER, MEMBER, COLLABORATOR) in the job's 'if:',
or the commenter's permission in a first step
```

**Fix:**

```yaml
if: >-
  github.event.issue.pull_request &&
  contains(fromJSON('["OWNER", "MEMBER", "COLLABORATOR"]'), github.event.comment.author_association) &&
  startsWith(github.event.comment.body, '/test')
```

Other rules' output is unchanged. `--list-rules` now lists 10 rules.

## v0.19.0 — Your own actions that run a script (2026-11-14)

### `--script-input` and the `script-inputs` input

v0.18.0 taught WG004 and WG008 the script inputs of 14 public actions. In-house actions that
run an input as a script weren't known. Now you can name them:

```bash
workflow-guard --script-input my-org/deploy:commands --script-input my-org/notify:message,on_failure
```

or, in the GitHub Action:

```yaml
- uses: Gallileee/workflow-guard@<sha>  # v0.19.0
  with:
    script-inputs: |
      my-org/deploy:commands
      my-org/notify:message,on_failure
```

Those inputs are then checked exactly like `run:`. The message names your action:

```
.github/workflows/deploy.yml:14:21: WG004 [high] 'github.event.pull_request.title' can be set by
outsiders and is pasted into a script; pass it through 'env:' and use the variable instead
(my-org/deploy runs its 'commands' input as a script)
```

- Names match without case; an action in a subfolder (`my-org/actions/deploy:run`) works too.
- Naming a listed action adds to its inputs and keeps its advice (`appleboy/ssh-action:script_after`).
- A malformed value (no `:`, an `@version`, a local `./` path) is an error before anything is
  checked.

Other rules' output is unchanged.

## v0.18.0 — WG004 checks actions that run a script (2026-11-13)

### Script inputs of actions

WG004 (untrusted `${{ }}` pasted into code) and WG008 (secrets pasted into code) looked only at
`run:` and `actions/github-script`. Many workflows run their commands through an action
instead: over SSH, in a container, with retries. Their script inputs are now checked too:

| Action | Inputs |
|--------|--------|
| `appleboy/ssh-action` | `script` |
| `garygrossgarten/github-action-ssh`, `google-github-actions/ssh-compute` | `command` |
| `addnab/docker-run-action` | `run` |
| `uraimo/run-on-arch-action` | `run`, `install`, `setup` |
| `nick-fields/retry`, `nick-invision/retry` | `command`, `on_retry_command`, `new_command_on_retry` |
| `Wandalen/wretry.action` | `command` |
| `azure/cli`, `azure/powershell` | `inlineScript` |
| `cypress-io/github-action` | `build`, `start`, `command`, `install-command` |
| `mathiasvr/command-output` | `run` |
| `jannekem/run-python-script-action` | `script` |

The message names the action and, where the step's `env:` doesn't reach the script, how to pass a
variable there:

```
.github/workflows/deploy.yml:16:19: WG004 [high] 'github.event.pull_request.title' can be set by
outsiders and is pasted into a script; pass it through 'env:' and use the variable instead
(appleboy/ssh-action runs its 'script' input as a script; on the server, pass it with the
action's 'envs:' input)
```

Detours (`env:`, step and job outputs, local callers) are followed into these inputs as into
`run:`. Other inputs of the same actions (`host:`, `key:`) are data and stay unreported.

Other rules' output is unchanged.

## v0.17.0 — WG009 sees git checkouts in scripts (2026-11-13)

### Checking out with git or gh in a script

WG009 now also reports a `workflow_run` workflow that brings the triggering run's commit into
the working tree from a `run:` script (high), not only with `actions/checkout`:

- `git checkout`, `git switch`, `git fetch`, `git pull`, `git reset` or `git worktree add` with
  `github.event.workflow_run.head_sha`, `head_branch` and the like, also as `git -C dir ...` and
  across `\` line continuations;
- the same through an `env:` variable of the workflow, job or step (`git checkout "$HEAD_SHA"`,
  `${{ env.HEAD_SHA }}`); a step's `env:` overrides the job's, as on GitHub;
- `gh pr checkout` of the triggering run's pull request.

```
.github/workflows/preview.yml:14:9: WG009 [high] checks out the triggering run's code with git
or gh in a script, under 'workflow_run', which runs with secrets and a write token; the
triggering run can be a pull request from a fork, and its code then runs here
```

### `branches:` is not a protection

A `branches: [main]` filter under `on.workflow_run` matches the head branch of the triggering
run. For a fork's pull request that is the fork's own branch, which it can call `main`. WG009
findings now say so when such a filter (or `branches-ignore:`) is present, instead of leaving
the impression that the filter made the workflow safe.

Other rules' output is unchanged.

## v0.16.0 — WG009: workflow_run (2026-11-13)

### New rule: WG009 workflow-run

A `workflow_run` workflow runs with your repository's secrets and a write token, but the run that triggered it may have built a pull request from a fork. WG009 reports when such a workflow uses that run's code or files:

- **high:** `actions/checkout` of the triggering commit (`github.event.workflow_run.head_sha`, `head_branch`, `head_repository`, …). The fork's code then runs with your secrets.
- **high:** the triggering run's artifacts unpacked into the workspace, followed by a `run:` step or a local action in the same job. The artifact can replace your scripts and config before they run.
- **medium:** any other download of those artifacts. Treat them as data.

These count as artifact downloads:
- `actions/download-artifact` with `run-id:`
- `dawidd6/action-download-artifact`
- `gh run download`
- `downloadArtifact` in a github-script

If every workflow listed under `on.workflow_run.workflows` is in the checked files and none of them runs on `pull_request`, nothing is reported. Those runs only build your own commits. Findings name the workflow that makes the run untrusted.

**Fix:** download to `${{ runner.temp }}`, never check out the triggering commit, and don't run, source or paste the files.

Other rules' output is unchanged. `--list-rules` now lists 9 rules.

## v0.15.0 — Every tainted caller in the message (2026-11-13)

Since v0.12.0, a WG004/WG007 finding inside a local reusable workflow or action showed only the
**worst** caller. With several callers passing untrusted text, you fixed one, re-ran, and found
the next. Now every one of them is named:

```
.github/workflows/label.yml:12:14: WG004 [high] 'inputs.title' carries 'github.event.issue.title',
which outsiders can set (via with.title in .github/workflows/issues.yml (job 'label')) and is
pasted into a script; pass it through 'env:' and use the variable instead; other callers pass
untrusted text too: with.title in .github/workflows/triage.yml (job 'label')
('github.event.pull_request.title')
```

- The worst caller still leads as the detour; the others follow, highest severity first, then
  in file order, without duplicates.
- Callers that pass clean values aren't listed, and with a single tainted caller the message is
  unchanged.
- Works for reusable workflows and local actions, through `env:` detours and chains.

Code scanning: SARIF fingerprints include the message, so a finding that gains a caller list
appears as a new alert (the old one closes).

```yaml
- uses: Gallileee/workflow-guard@3823d2fc5436ec3cdcea03625e50d54c4aab4a96  # v0.15.0
```

298 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.14.0...v0.15.0

## v0.14.0 — Outputs come back: follow local actions and reusable workflows to the caller (2026-11-13)

v0.12.0 and v0.13.0 followed untrusted text **into** local reusable workflows and actions.
v0.14.0 follows it **back out**:

- After a step with an `id` that runs a local action (`uses: ./.github/actions/<name>`),
  `${{ steps.<id>.outputs.<name> }}` carries whatever the action's `outputs.<name>.value`
  carries: a PR title the action read itself, or an input handed straight back.
- After a job that calls a local reusable workflow, `${{ needs.<job>.outputs.<name> }}`
  carries whatever its `on.workflow_call.outputs.<name>.value` carries.
- Each call is worked out with its own `with:` values, so a clean call doesn't inherit the
  title another call passed to the same action.
- WG007 (`$GITHUB_ENV` / `$GITHUB_PATH`) sees these outputs too.

```
.github/workflows/label.yml:9:14: WG004 [high] 'steps.meta.outputs.title' carries
'github.event.pull_request.title', which outsiders can set (via env.TITLE (step 'meta') ->
steps.meta.outputs.title -> outputs.title of .github/actions/pr-meta/action.yml ->
steps.meta.outputs.title) and is pasted into a script; ...
```

Outputs of remote actions and reusable workflows (`uses: owner/repo...`) are still trusted;
only files in the checked repository are read.

```yaml
- uses: Gallileee/workflow-guard@a16822661831a0cfef65ffb805000dd9a592e66e  # v0.14.0
```

292 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.13.0...v0.14.0

## v0.13.0 — Local actions: follow what the calling step passes in (2026-11-13)

v0.12.0 linked reusable workflows to their callers. v0.13.0 does the same for **local actions**:

- A step with `uses: ./.github/actions/<name>` (or `uses: ./` for an `action.yml` at the
  repository root) is linked to that action when both files are checked, which the default
  does (`.github/workflows/`, a root `action.yml` and `.github/actions/`).
- The step's `with:` values are read with what is tainted at that step: `env:` at every level,
  the step's own included, and earlier step outputs.
- The action's `${{ inputs.* }}` in `run:` then carries what its callers really pass: **high**
  for a comment body or PR title, **no finding** when every local caller passes clean values.
  Before, it was always medium.
- Chains work too: a composite action running another local action, and a reusable workflow
  running a local action.

```
.github/actions/comment/action.yml:9:12: WG004 [high] 'inputs.body' carries
'github.event.comment.body', which outsiders can set (via env.BODY (step 1 of job 'reply')
-> with.body in .github/workflows/reply.yml:7) and is pasted into a script; ...
```

An action with no caller among the checked files keeps the medium finding.

```yaml
- uses: Gallileee/workflow-guard@2078311d18e4c3befd7ab37333fabefef7a0f257  # v0.13.0
```

280 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.12.0...v0.13.0

## v0.12.0 — Reusable workflows: follow what the caller passes in (2026-11-13)

WG004 (and WG007) now look at **reusable workflows** (`on: workflow_call`):

- `${{ inputs.title }}` pasted into `run:` or a github-script of a reusable workflow is reported
  (medium), like a composite action's inputs: any caller may pass untrusted text. Inputs with
  `type: boolean` or `type: number` can't carry text and are skipped.
- When the **caller is in the same repository** (`jobs.<id>.uses: ./.github/workflows/x.yml`),
  workflow-guard reads what it really passes in `with:`. A `pull_request_target` workflow
  passing `${{ github.event.pull_request.title }}` makes it **high**, and the message names the
  caller's file and job; callers passing only clean values mean no finding. `needs.*.outputs`
  and chains of reusable workflows are followed.

```
.github/workflows/label.yml:12:14: WG004 [high] 'inputs.title' carries
'github.event.pull_request.title', which outsiders can set (via with.title in
.github/workflows/triage.yml (job 'label')) and is pasted into a script; ...
```

Callers are linked only when both files are checked in the same run, which is the default
(`.github/workflows/`).

```yaml
- uses: Gallileee/workflow-guard@6020472cbd3268b94220325921ce6497f4d7c9f5  # v0.12.0
```

267 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.11.0...v0.12.0

## v0.11.0 — WG008: secrets exposure (2026-11-09)

New rule **WG008 `secrets-exposure`** for three ways a workflow hands out secrets without any
injection:

- **`${{ secrets.X }}` pasted into `run:` or a github-script** (medium). The secret becomes part
  of the script text: quotes or `$` in it break the script, and `set -x`, an error message or a
  process listing can show it. GitHub's log masking only catches exact matches. Pass it through
  `env:` and use `"$X"`.
- **`toJSON(secrets)`** anywhere (high): every secret of the repository in one value.
- **`secrets: inherit`** on a reusable workflow from another repository (medium): all secrets go
  to code that lives elsewhere. List the ones it needs instead.

Passing a secret through `env:` or to an action's `with:` stays fine.

```yaml
- uses: Gallileee/workflow-guard@ad49d2071c05f5f58a571b08aa1b9f82f8fef412  # v0.11.0
```

250 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.10.0...v0.11.0

## v0.10.0 — Multi-line writes and github-script outputs (2026-11-09)

The tracker behind WG004 and WG007 now reads the ways workflows actually pass values on:

- `{ ... } >> "$GITHUB_OUTPUT"` groups (over several lines or on one), `cat <<EOF >> "$GITHUB_ENV"`
  heredocs, and multi-line `name<<DELIMITER` values, which is how issue and PR bodies get passed on.
- `actions/github-script`: `core.setOutput`, `core.exportVariable` and `core.addPath`, with
  `context.payload.*` read as `github.event.*` and `process.env.NAME` as the env variable.
- WG007 points to the exact line inside a block or a github-script.

```yaml
- uses: Gallileee/workflow-guard@53e5b2efc68a768264f3b5002410ff85885ae794  # v0.10.0
```

232 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.9.0...v0.10.0

## v0.9.0 — WG007: untrusted text in $GITHUB_ENV / $GITHUB_PATH (2026-11-09)

New rule **WG007 `untrusted-github-env`**: untrusted text appended to `$GITHUB_ENV` or
`$GITHUB_PATH`, e.g. `echo "TITLE=$TITLE" >> "$GITHUB_ENV"` with a pull request title in `TITLE`.
There is no `${{ }}` in the script, so WG004 can't see it, but a title with a line break sets any
variable for the later steps (`BASH_ENV`, `LD_PRELOAD`, `NODE_OPTIONS`) and runs the sender's code;
`$GITHUB_PATH` can put their directory first in `PATH`. High; medium for a composite action's inputs.

```yaml
- uses: Gallileee/workflow-guard@f50a28bcfe5ed2247792adcd169a5801f56ddebf  # v0.9.0
```

213 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.8.0...v0.9.0

## v0.8.0 — WG004 follows untrusted values on a detour (2026-11-09)

WG004 (template injection) used to see only direct uses. It now walks each job's steps in order
and follows untrusted values through `env:` (workflow, job and step level), `$GITHUB_ENV`,
`$GITHUB_OUTPUT` and job outputs read via `needs`, so this is reported too:

```yaml
env:
  TITLE: ${{ github.event.pull_request.title }}
steps:
  - id: meta
    run: echo "title=$TITLE" >> "$GITHUB_OUTPUT"
  - run: echo "${{ steps.meta.outputs.title }}"   # reported, with the detour in the message
```

A clean value at a lower level removes the taint; `"$TITLE"` in a script stays fine.

```yaml
- uses: Gallileee/workflow-guard@349a8dcf3a23584b79290a3b82336ea2c12d6982  # v0.8.0
```

198 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.7.0...v0.8.0

## v0.7.0 — `--fix` keeps the file's comment style (2026-11-09)

`--fix` wrote two spaces before the added `# v4` comment, so repositories formatted with
Prettier (one space) failed their format check after every fix. The gap now comes from
`--comment-spaces N`, else the file's own end-of-line comments, else one space if the repository
uses Prettier (config file or `package.json`), else two.

```yaml
- uses: Gallileee/workflow-guard@82d701cf876d01e369f69ffda271de76046c9718  # v0.7.0
```

177 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.6.0...v0.7.0

## v0.6.0 — A real expression reader (2026-11-09)

`${{ }}` expressions are parsed by a small lexer instead of matched with regular expressions.

- Now caught: `github.event['pull_request']['title']`, `github['head_ref']`, any letter case
  (`GITHUB.EVENT.ISSUE.BODY`), and `toJSON(github.event)`, which prints every field.
- No longer reported: a quoted string that only looks like a context (`'github.head_ref'`).
- WG005 reads `ref:` the same way and treats `refs/pull/...` as the pull request's code.

```yaml
- uses: Gallileee/workflow-guard@1492aecf7fccd88bc2c96db454f1e87b13626fa6  # v0.6.0
```

150 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.5.0...v0.6.0

## v0.5.0 — Composite and Docker actions (2026-11-09)

workflow-guard now checks `action.yml` files as well as workflows: the steps of composite actions
get WG001, WG004 and WG006, a Docker action's `docker://` image gets WG001, and
`${{ inputs.* }}` pasted into `run:` of a composite action is reported (medium). Without
arguments it checks `.github/workflows/`, `action.yml` at the root and `.github/actions/**/action.yml`.

```yaml
- uses: Gallileee/workflow-guard@56d4f43be878a99f49fdeed79506163cb5272bf9  # v0.5.0
```

110 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/compare/v0.4.0...v0.5.0

## v0.4.0 — Use it as a GitHub Action or pre-commit hook (2026-11-09)

The first tagged release. workflow-guard is a small, readable checker for security mistakes in
GitHub Actions workflows (rules WG001–WG006: unpinned actions, missing or `write-all`
permissions, template injection, `pull_request_target`, persisted checkout credentials), with
`--fix` to pin actions to commit SHAs and `--format sarif` for code scanning (built in 0.1–0.3).

New in this release:

- **GitHub Action**: `uses: Gallileee/workflow-guard@<sha>` checks `.github/workflows` and shows
  findings as annotations on the pull request, with no extra permissions. Inputs: `paths`,
  `format`, `output`, `fail-on`, `min-severity`, `ignore`, `python-version`.
- **pre-commit hook**: `id: workflow-guard`.
- `--format github`: annotations, escaped so a line break can't start another workflow command.

```yaml
- uses: Gallileee/workflow-guard@c9201e515f48fb008d9114c307eb6578e99148e9  # v0.4.0
```

93 tests. **Full changelog**: https://github.com/Gallileee/workflow-guard/commits/v0.4.0
