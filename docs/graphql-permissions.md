# What GitHub's GraphQL API asks of the `GITHUB_TOKEN`

GitHub documents permissions for its REST API, not for GraphQL. These were measured on 2027-01-01 in a private repository (anyone may read
a public one, so it shows nothing): 24 jobs, each with another set of `permissions:`, ran the same 25 queries; the eight that may write
also ran 38 mutations, each job on an issue and a pull request of its own. What is listed is the smallest set that worked.
`graphql.py` is made to agree with it.

## Reading

| Read | Needs |
|---|---|
| `repository { id nameWithOwner }` | nothing |
| `pullRequest`, its author, labels, comments, review threads and files; `pullRequests { totalCount }` | `pull-requests: read` |
| its `commits { nodes { commit } }`, its `headRef` | and `contents: read` |
| its `statusCheckRollup { state }` | and `checks: read` or `statuses: read` |
| the contexts of `statusCheckRollup` | `checks: read` for a check run, `statuses: read` for a status |
| `checkSuites` of a commit, and the `workflowRun` of each | `contents: read`, `checks: read` and `actions: read` |
| `issue`, its comments; `issues { totalCount }` | `issues: read` |
| `labels` of the repository | `issues: read` or `pull-requests: read` |
| `defaultBranchRef`, `object`, `latestRelease` | `contents: read` |
| a comment by its id | `issues: read` or `pull-requests: read`, as it is on one or the other |

**Two don't fail, they leave things out.** `closingIssuesReferences` of a pull request is an empty list without `issues: read`, and `search`
finds only what the token may read. A check like "is an issue linked?" then says no.

## Writing

| Mutation | Needs |
|---|---|
| `updateIssue`, `closeIssue`, `reopenIssue` | `issues: write` |
| `updatePullRequest`, `closePullRequest`, `reopenPullRequest`, `addPullRequestReview`, `addPullRequestReviewThreadReply` | `pull-requests: write` |
| `addComment`, `addReaction`, `removeReaction`, `minimizeComment`, `unminimizeComment`, `addLabelsToLabelable`, `removeLabelsFromLabelable` | `issues: write` on an issue or a comment there, `pull-requests: write` on a pull request |
| `resolveReviewThread`, `unresolveReviewThread`, `convertPullRequestToDraft`, `markPullRequestReadyForReview`, `disablePullRequestAutoMerge` | `contents: write` **and** `pull-requests: write` |
| `enablePullRequestAutoMerge`, `mergePullRequest` | the same: with less it was refused, with both the answer was that the repository doesn't allow it |
| `createCommitOnBranch` | `contents: write` |

## What `gh` needs

`gh` uses GraphQL for most of its commands. Measured the same way, with the version on GitHub's runners on that day:

| Command | Needs |
|---|---|
| `gh pr view`, `gh pr view --json statusCheckRollup`, `gh pr checks` | `actions`, `checks`, `contents`, `pull-requests` and `statuses: read`, if the pull request has checks; it fails when one is missing |
| `gh pr view --json title,body,author,labels` (also `headRefName`, `files`), `gh pr list` | `pull-requests: read` |
| `gh pr view --json commits` (also `comments,reviews`), `gh pr diff` | and `contents: read` |
| `gh issue view`, `list`, `status` | `issues: read` |
| `gh run list`, `gh workflow list` | `actions: read` |
| `gh release view`, `list`, `gh repo view` | `contents: read` |
| `gh pr comment`, `edit`, `review`, `close`, `reopen`, `lock`, `unlock` | `pull-requests: write` |
| `gh pr ready`, `gh pr merge`, `gh pr update-branch` | `contents: write` and `pull-requests: write` |
| `gh issue comment`, `edit`, `close`, `reopen`, `lock`, `unlock`, `create` | `issues: write` |

Not measured: discussions (GitHub's documentation of `discussions: write` covers them), projects (the `GITHUB_TOKEN` can't reach them),
and every mutation that isn't listed.
