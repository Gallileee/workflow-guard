# Quiet holes in the github-script evaluator

**Goal:** `jscript.run` never says "fails" for a script that passes in Node. That answer makes
WG010 say nothing, so a wrong one hides a real hole; "unknown" only costs a finding too many.

1. **The known ways.** Three things kept per run: names that code which isn't followed may write
   at any time (always unknown), functions and objects that went behind an unknown value (a call
   or a write through one touches them all), and values waiting for the rest of their expression
   (kept in cells, so a write to them is seen). Rejected: running an unfollowed callback zero or
   one time. It may run twice, or later, after the script's own writes.
2. **A differential test.** Seeded random scripts run in Node and in the evaluator. A short
   run in CI, a long one by hand. It reports how many scripts it could compare.
3. **If time remains:** the construct github-script steps in the corpus are given up on for most.

## Acceptance criteria

1. Each known example, and variants of it, is unknown or right; what was followed and right stays.
2. The test fails on main, passes on the branch, and says how much it compared. Without Node it
   skips and says so; in CI a missing Node is an error.
3. Findings on the 654-file corpus and results on its 2,028 github-script steps: every
   difference from main explained. No step takes minutes.
