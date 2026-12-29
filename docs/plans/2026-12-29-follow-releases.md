# WG011 follows releases into local actions and called workflows

**Goal:** a release that is split over files is seen as one. Many repositories build in `./.github/actions/setup` or
`build.yml` and publish in `release.yml`; WG011 looked at one file's jobs, so it missed most of those.

## How

A new module, `runs.py`, writes a run out: the jobs of a workflow with called workflows in their place (`jobs_of`), and
the steps of a job with local composite actions in theirs (`steps_of`). Each part comes with the values it sees:
`inputs.*` is what the caller passes, or the default. WG011 then asks its two questions about that flat list.

- **Where it is reported:** in the file that puts the two halves together. A cache in a local action: at the step that uses the
  action (as before). A cache in a called workflow whose artifacts the caller publishes: at the job's `uses:`. Both
  halves in one called workflow: in that workflow only.
- **A called workflow** is checked for an unknown caller, as before, and also once for each kind of run its
  checked callers have, so `cache: ${{ inputs.cache }}` has an answer.
- **`cache-mode: none`** on the calling job or workflow holds for the called one too (GitHub's reference: a caller's
  explicit mode limits the called workflow).

**Rejected:** a finding in the action's own file. Whether its cache matters depends on who uses it.

## Acceptance criteria

1. Seen: a publish, a cache, an upload or a download inside a local action, nested ones too; artifacts between the jobs of
   a caller and a called workflow in both directions, and between two called workflows.
2. An input that turns the cache or the publish off (passed or by default) keeps it quiet; one that isn't known may
   publish and doesn't restore. Types as GitHub has them: an action's inputs are text, a workflow's boolean is a boolean.
3. One finding per place, none twice in caller and called workflow.
4. Loops and actions that multiply (20 levels of two calls each) end in under a second or two.
5. Corpus: every finding of v0.52.0 stays word for word, or its absence is explained; new ones are read by hand.
