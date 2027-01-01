# GraphQL calls: which permissions they need

**Goal:** a job that calls `github.graphql(...)` or `gh api graphql` gets its `permissions:` worked out like any other.

**Why:** in the corpus (654 files) 12 jobs without `permissions:` have nothing else that isn't understood; they stop at "GraphQL
calls aren't read". Steps in PowerShell, the other candidate, would change about 5 findings.

**Architecture:** GitHub publishes no table of permissions for GraphQL (github/docs issue 8925), only the schema. So the
query is parsed and followed from type to type through the schema, and each *type* has a permission: whoever reads a
`PullRequest` needs `pull-requests: read`. `scripts/graphql_types.py` cuts the types named in `graphql.py` out of the public schema.

## Rules it keeps

1. A field, type or mutation that isn't in the tables makes the job unknown, by name. Nothing passes for not looking dangerous.
2. Reading errs on the side of more: `commits { nodes { commit } }` also gets `contents: read`. Too little breaks a run.
3. A mutation is listed only with evidence. Discussions: GitHub's documentation of `discussions: write`, and every job in the corpus.
   Merging and auto-merge: what `gh pr merge` gets, which makes the same call. `minimizeComment`, `addReaction` and the
   draft mutations stay unknown: their authors disagree, and the kind of comment doesn't show in the query.
4. A query that is put together (`"..." + x`, `${fields}` among the fields, a file) is unknown. A `${number}` in an argument is fine.

## Files

- `src/workflow_guard/graphql.py`: `wanted(text: str) -> dict[str, str]` (permissions, and what asks for them), raises `Unread`.
- `src/workflow_guard/graphql_types.py`: generated, one line per type: `name field field:Type ...`.
- `permissions.py`: the query of `github.graphql(...)`, in place or in a `const`. `token_commands.py`: `-f query=...` of `gh api graphql`.

## Review focus

- A name assigned twice, or also a parameter: unknown, not the first text.
- Fragments that use each other, in a loop or doubling a level: an answer at once.
- `issues(first: 1) { totalCount }` reads issues, though no issue is selected.
- `node(id:)` says nothing by itself; only its fragments do.
- `#` comments, strings with braces, aliases and directives.

## Acceptance

- The tests above; the corpora: findings the same but for the advice, each newly fixed file read by hand.
- Jobs that use GraphQL and declare `permissions:` are compared with what comes out.
