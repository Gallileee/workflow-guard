# Which `permissions:` a job needs

Why: WG002 said "no 'permissions:'" and "add e.g. contents: read". That breaks a job that comments on an issue, so
people leave it. Finding out what each job needs is the actual work, and most of it can be read from the file.

## How the needs are found

The GITHUB_TOKEN reaches code in four ways only, and each can be seen in the workflow:

1. **An action's input**, given or by default (`default: ${{ github.token }}` in its `action.yml`). A table says what
   widely used actions do with it; an action without such a default gets the token only if the step hands it over.
2. **`actions/github-script`**: each `github.rest.<area>.<method>` is looked up in GitHub's own table of permissions per
   REST call (`api.py`, generated).
3. **`env:` or a paste into a script**: `gh` commands by a table, `gh api` and `curl` by their route.
4. **git's credentials left by `actions/checkout`**: `git push` needs `contents: write`.

Besides it, some steps ask for an OIDC token (`id-token: write`).

## Rules it keeps

0. A command passes because it is on a list of harmless ones, never because it doesn't look dangerous. (The other way round was tried
   first; an independent test found over 50 commands it let through.)
1. Whatever isn't understood makes the job **unknown**, with the reason: an action not in the tables that gets the token, a
   GraphQL call, a script that hands the token to a program. Then nothing is suggested for the file as a whole and `--fix` leaves it.
2. When two permissions would do and the file doesn't say which, both are given. Too much is reported by nobody; too little
   breaks a release.
3. A reusable workflow gets a suggestion but no fix: asking for more than its caller allows is an error for the whole run.

## Acceptance

- The corpus (654 files) has over 500 workflows that already declare permissions. Where a job is understood, what is
  worked out is compared with what its authors wrote. Every job where something they granted is missing is read by hand.
- `--fix` for WG002 and WG003: the result parses, equals the old file plus the permissions, a second run changes nothing.
- WG002's findings stay the same in number and place; only their text says more.
