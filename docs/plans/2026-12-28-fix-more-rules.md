# `--fix` repairs the workflow, not only the pins

Why: on the corpus (654 files) `--fix` could repair WG001 only. The next most common findings are WG006 (644),
WG008 (143) and WG004 (67): the fix is mechanical, but easy to get wrong by hand (quotes, `'...'`, heredocs).

## What it does

- **WG004, WG008** in `run:` (bash, sh) and `actions/github-script`: the expression moves to the step's `env:`
  and the script reads the variable, quoted for the place it stands in.
- **WG006**: `persist-credentials: false`, where nothing in the job can need the token in `.git/config`.
- `--diff` prints the changes and writes nothing.

## Rules it keeps

1. Same behaviour for values without special characters. Anything unsure is left alone, with the reason.
2. A finding goes away only if nothing visible in the script can run the value: not in `eval`, `ssh`, `sed`, ...
   A value that is kept (variable, file, function) moves only if the script runs no text it puts together.
   (Following the value from variable to variable was tried first. An independent test found over 30 detours
   it missed, so it was replaced by this rule.)
3. New variables have names no tool reads (`SECRET_GH_TOKEN`, not `GH_TOKEN`: `gh auth login` refuses to run
   with that one set) and none the script or an outer `env:` uses.
4. Every byte outside the edits stays. The result is parsed again and must equal the old file plus the edits.

## Acceptance

- Random bash and JavaScript, run before and after the fix: the same output for harmless values, and for
  hostile ones nothing of the value runs.
- The corpus: every fixed file parses, `bash -n` accepts every changed script that it accepted before, no new
  finding except WG007 where the value goes to `$GITHUB_ENV`, a second `--fix` changes nothing.
- A sample of the changes on real workflows read by hand.
