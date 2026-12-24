# A baseline, and WG011 cache poisoning

**Goal:** two things a user of the linter notices: a repository with many old findings can turn the
check on today, and releases built from a shared cache are reported.

## Baseline

`--write-baseline` saves the findings to JSON; `--baseline` (also a setting and an action input)
hides them. A finding's identity is file, rule, severity and message; lines are left out, also those
inside messages.

**Rejected:** the source line as identity (WG002's message names the jobs without permissions; with
the line alone, a new job would be hidden). Finding the baseline without naming it: a file that hides
findings should be asked for.

## WG011

1. A job that restores a cache and publishes, or whose artifacts a later job publishes: low. GitHub
   made the cache read-only for low-trust triggers in June 2026, so an attacker first needs a foothold
   in a trusted run (a compromised dependency is enough).
2. `cache-mode: write` on a job outsiders can start, which undoes that protection: medium, high with
   a checkout of their code.

Sources: GitHub's dependency caching reference, zizmor's `cache-poisoning` audit.

## Acceptance criteria

1. Moved lines, another working directory and Windows paths don't bring an accepted finding back; a
   new one, a worse one and one more of the same kind are reported.
2. A run over some files or rules doesn't change or complain about the rest of the baseline. A
   missing or broken baseline is an error, not "everything is new".
3. WG011 is quiet when the cache step can't run in the run that publishes, when an input's value is
   unknown, and with `cache-mode: none`.
4. Corpus: findings of WG001 to WG010 unchanged; a sample of WG011's read by hand.
