# Lexical scope for functions (jscript)

**Goal:** in the evaluator behind WG010 a function sees the names where it was written, not
where it is called. Today it runs with the caller's names, so a closure loses what it kept and
a block that hides a name the function uses makes the script unknown.

**Approach:** split what a name *means* from what it *holds*. Every declaration gets a cell of
its own each time its block or function runs; `_Env.names` maps cells to values (per path) and
`_Env.scope` maps the names in sight to cells. `_Fn` keeps the scope it was written in. Cells
nothing can reach are dropped when their block or call ends, so equal paths still merge and
loops still settle.

Rejected: renaming every declaration while parsing. It can't tell two calls of the same function
apart (`counter()` twice), and hidden slots (v0.44.0) can't outlive the call either.

**Scope:** `src/workflow_guard/jscript.py`, `tests/test_jscript.py`,
`tests/test_required_scripts.py`. Version 0.45.0 (released) to 0.46.0.

## Acceptance criteria

1. A function called where a block, parameter or loop hides a name it uses reads and writes the
   name from where it was written.
2. A function returned from a call or kept in a loop keeps that call's or round's names.
3. A required file's functions share the file's names, and what they write there stays.
4. `o.x = (o.y = 1, 2)` keeps both writes; a value that puts another object there doesn't
   move the write to it.
5. What can't be followed stays unknown or Unsupported. The evaluator never says "fails" for a
   script that passes in Node (random scripts, both run).
6. Findings on the 654-file corpus: every difference from main explained.
