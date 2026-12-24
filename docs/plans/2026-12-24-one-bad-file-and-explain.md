# One bad file, and --explain

Why: the linter reads files from strangers' pull requests. One value the output can't encode, or
one alias inside its own anchor, ended the run with a traceback and no finding for any file. And a
person who gets `WG009` in a log had to find the README to learn what it means.

Acceptance criteria:

1. Whatever is in one workflow, the other files are checked and reported, the bad file is named, and
   the exit code is 2. Tested in all four formats.
2. Every format prints on a UTF-8, cp1250, cp1252 and ASCII stream. What can't be shown is escaped.
3. `--explain ID` prints what the rule finds, a reported and a fixed example and how to accept a
   finding; without an id, the list of rules. Works outside a repository.
4. The README's rule table is built from the same `RULES`; a test compares them. Each bad example is
   reported by exactly its rule, each fixed one by none, and the ignore comment shown works.
5. Corpus: the findings are identical to v0.49.0's.
