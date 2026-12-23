"""shell.py: does a bash script exit for a commenter who can't write?"""

import pytest

from workflow_guard.conditions import STRANGER, UNKNOWN, UNTRUSTED_ASSOCIATIONS
from workflow_guard.shell import always_fails, api_fails, script_outputs


def fails(script: str, **variables: object) -> bool:
    """For every association that can't write (A), with a stranger's login (L)."""
    results = {always_fails(script, {"A": a, "L": STRANGER, **variables}) for a in UNTRUSTED_ASSOCIATIONS}
    assert len(results) == 1, "the same for every association"
    return results.pop()


@pytest.mark.parametrize(
    "script",
    [
        'case "$A" in\n  OWNER|MEMBER|COLLABORATOR) ;;\n  *) echo "no"; exit 1 ;;\nesac\n',
        "case $A in (OWNER) echo ok ;; (*) exit 2 ;; esac",
        'if [ "$A" != "OWNER" ] && [ "$A" != "MEMBER" ]; then\n  echo no\n  exit 1\nfi\necho ok',
        'if [[ "$A" == "OWNER" || "$A" == "MEMBER" ]]; then\n  echo ok\nelse\n  exit 1\nfi',
        'if [ "$A" = OWNER ]; then echo ok; elif [ "$A" = MEMBER ]; then echo ok; else exit 1; fi',
        '[[ "$A" =~ ^(OWNER|MEMBER|COLLABORATOR)$ ]] || exit 1',
        "[[ $A == OWN* ]] || exit 1",
        'test "$A" = OWNER || exit 1',
        '[ "$A" = OWNER -o "$A" = MEMBER ] || exit 1',
        '! [ "$A" != OWNER ] || exit 1',
        # `bash -e`: a failing test on its own line ends the script.
        '[[ "$A" == "OWNER" ]]\necho go',
        # A flag set in a case and checked later.
        'OK=false\ncase "$A" in OWNER|MEMBER) OK=true ;; esac\nif [ "$OK" != "true" ]; then exit 1; fi',
        # The login: a stranger is none of the names written down.
        'if [ "$L" != "octocat" ]; then exit 1; fi',
        '[ -z "$A" ] && exit 0\n[ "$A" = OWNER ] || exit 1',
        # Comments, redirections, continuations, ${VAR}.
        '# who?\ncase ${A} in OWNER) ;; *) echo "no #1" >> "$GITHUB_STEP_SUMMARY" 2>&1; exit 1;; esac # end',
        'if [ "$A" != OWNER ] \\\n  && [ "$A" != MEMBER ]; then exit 1; fi',
        # What a command prints is unknown, but it doesn't decide anything here.
        'NOW=$(date)\nCOUNT=`ls | wc -l`\n[ "$A" = OWNER ] || exit 1',
        # The event is known.
        'if [ "$E" = "workflow_dispatch" ]; then exit 0; fi\n[ "$A" = OWNER ] || exit 1',
    ],
)
def test_scripts_that_exit_for_everyone_who_cant_write(script):
    assert fails(script, E="issue_comment") is True


@pytest.mark.parametrize(
    "script",
    [
        # Deny-lists let the others through.
        'if [ "$L" = "bot" ]; then exit 1; fi',
        '[ "$A" != OWNER ] && echo "not the owner"\necho go',  # && isn't the last command
        # `set +e` turns off the exit on a failing test.
        'set +e\n[ "$A" = OWNER ]\necho go',
        'set +o errexit\n[ "$A" = OWNER ]\necho go',
        # Something unknown decides.
        'case "$A" in OWNER) exit 0;; esac\nif [ "$(gh api x)" -ge 5 ]; then exit 0; fi\nexit 1',
        '[ "$A" = OWNER ] || [ "$X" = yes ] || exit 1',
        '[ "$A" = OWNER ] || exit $CODE',
        '[ "$A" = OWNER ] || exit',
        # An exit in a pipeline ends only that part.
        '[ "$A" = OWNER ] || echo no | exit 1',
        # A compound command's status is not followed.
        'if [ "$A" = OWNER ]; then true; fi && exit 1',
        # Never exits.
        'echo "$A"',
        # Not followed: loops, subshells, background jobs, heredocs, bad syntax.
        "eval 'exit 1'",
        "source ./check.sh\nexit 1",
        "select x in a b; do exit 1; done",
        "( exit 1 )",
        "exit 1 &",
        "cat <<EOF\nx\nEOF\nexit 1",
        'echo "unclosed',
        'if [ "$A" = OWNER ]; then exit 1',
        "echo $(unclosed",
        # extglob isn't followed: unknown.
        "[[ $A == @(OWNER) ]] || exit 1",
    ],
)
def test_scripts_that_may_let_someone_through(script):
    assert fails(script) is False


def test_associations_are_told_apart():
    script = 'case "$A" in NONE|FIRST_TIMER) exit 1;; esac'
    assert always_fails(script, {"A": "NONE"}) is True
    assert always_fails(script, {"A": "CONTRIBUTOR"}) is False


def test_exit_codes():
    assert always_fails("exit 0", {}) is False
    assert always_fails("exit 256", {}) is False
    assert always_fails("exit 3", {}) is True
    assert always_fails("false", {}) is True  # bash -e
    assert always_fails("false || true", {}) is False
    assert always_fails(":", {}) is False


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ('[ -n "$L" ] || exit 1\nexit 1', True),
        ('[ -z "$L" ] && exit 0\nexit 1', True),
        ('[ "$L" = "$L" ] && exit 0\nexit 1', False),  # the same unknown name: can't tell
        ('[ "$L" ] || exit 0\nexit 1', True),
        ('[ "x$A" = "xOWNER" ] || exit 1', True),
        ('[ "$A" -eq 1 ] || exit 1', False),
        ('[[ "$A" == "OWN"* ]] || exit 1', True),
        ('[[ "$A" =~ [ ]] || exit 1', False),  # a bad regex
    ],
)
def test_tests(script, expected):
    assert fails(script) is expected


def test_too_many_paths_is_unknown():
    lines = [f'if [ "$X{i}" = y ]; then V{i}=1; else V{i}=2; fi' for i in range(8)]
    assert always_fails("\n".join([*lines, "exit 1"]), {}) is False


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # A case pattern that may match (an unknown word) is followed both ways.
        ('case "$X" in yes) exit 0;; esac\nexit 1', False),
        # Case patterns are globs.
        ('case "$A" in *CONTRIB*|FIRST*|NONE|MANNEQUIN) exit 1;; esac', True),
        # `set -e` doesn't act inside an if condition, nor on a negated command.
        ('if [ "$A" = OWNER ]; then exit 1; fi', False),
        ('if [ "$A" = OWNER ]; [ "$A" = MEMBER ]; then exit 1; fi', False),
        ('! [ "$A" != OWNER ]\necho go', False),
        # bash -e without pipefail: a pipeline's status is its last part's.
        ('[ "$A" = OWNER ] || exit 1 | true\necho go', False),
        # -o, -a and -n decide.
        ('[ "$A" = OWNER -o "$A" != OWNER ] && exit 1\nexit 0', True),
        ('[ "$A" != OWNER -a "$A" = OWNER ] || exit 1\nexit 0', True),
        ('[ -n "$A" ] && exit 1\nexit 0', True),
        # [[ == ]] with a glob on the right.
        ('[[ "$A" == *[A-Z]* ]] && exit 1\nexit 0', True),
    ],
)
def test_more_shell(script, expected):
    assert fails(script) is expected


# --- the permission API ------------------------------------------------------------------------

API = "gh api repos/o/r/collaborators/$U/permission"


def api(script: str, **variables: object) -> bool | None:
    return api_fails(script, {"U": STRANGER, **variables})


@pytest.mark.parametrize(
    "script",
    [
        f'P=$({API} --jq .permission)\ncase "$P" in admin|write) ;; *) exit 1;; esac',
        f'P="$({API} --jq \'.permission\')"\nif [ "$P" != "admin" ] && [ "$P" != "write" ]; then exit 1; fi',
        f'P=$({API} -q .role_name)\n[[ "$P" =~ ^(admin|maintain|write)$ ]] || exit 1',
        # A non-collaborator's 404 makes `|| echo none` give none (maybe after gh's error text).
        f'P=$({API} --jq .permission 2>/dev/null || echo none)\ncase "$P" in admin) ;; *) exit 1;; esac',
        f'P=$({API} --jq .permission || true)\n[ "$P" = admin ] || exit 1',
        f'P=$({API} | jq -r .permission)\n[ "$P" = admin ] || exit 1',
        # Without jq the output is JSON: equal to no word.
        f'P=$({API})\n[ "$P" = "admin" ] || exit 1',
        f"{API} --jq .permission | grep -qE 'admin|write' || exit 1",
        f"{API} --jq .permission | grep -q 'admin\\|write' || exit 1",
        f"{API} | jq -r .permission | grep -qx admin || exit 1",
        f"if ! {API} --jq .permission | grep -qwF write; then exit 1; fi",
        # The default variable for the commenter.
        'P=$(gh api "repos/$GITHUB_REPOSITORY/collaborators/$GITHUB_ACTOR/permission" --jq .permission)\n'
        '[ "$P" = admin ] || exit 1',
    ],
)
def test_api_scripts_that_exit_for_a_stranger(script):
    assert api(script, GITHUB_ACTOR=STRANGER) is True


@pytest.mark.parametrize(
    "script",
    [
        # Exits only when the call fails: a no is only reported.
        f'P=$({API} --jq .permission || exit 1)\necho "permission=$P" >> "$GITHUB_OUTPUT"',
        f'if P=$({API} --jq .permission); then echo "p=$P" >> "$GITHUB_OUTPUT"; else exit 1; fi',
        # A check that lets read through.
        f'P=$({API} --jq .permission)\ncase "$P" in none) exit 1;; esac',
        f"{API} --jq .permission | grep -q 'read\\|write' || exit 1",
        # Something unknown on the side.
        f'P=$({API} --jq .permission)\n[ "$P" = admin ] || [ "$X" = yes ] || exit 1',
        # set +e: the failed call doesn't end the script.
        f'set +e\nP=$({API} --jq .permission)\n[ "$P" = none ] && exit 1\necho go',
    ],
)
def test_api_scripts_that_may_let_a_stranger_through(script):
    assert api(script) is False


@pytest.mark.parametrize(
    "script",
    [
        # Not about the commenter.
        'P=$(gh api repos/o/r/collaborators/octocat/permission --jq .permission)\n[ "$P" = admin ] || exit 1',
        'P=$(gh api repos/o/r/collaborators/$PR_AUTHOR/permission --jq .permission)\n[ "$P" = admin ]',
        # Another jq filter: unknown.
        f'P=$({API} --jq .user.login)\n[ "$P" = admin ] || exit 1',
        # Not the permission API.
        '[ "$U" = octocat ] || exit 1',
        # Something it doesn't follow.
        f"while read -r p; do echo $p; done < <({API})\nexit 1",
        f"{API} | grep -q admin file.txt || exit 1",
        f"{API} | grep --quiet admin || exit 1",
        f"{API} | grep -qE 'a(' || exit 1",  # not a regex
    ],
)
def test_api_scripts_it_cant_decide(script):
    assert api(script) is None


def test_the_api_answer_is_used_only_in_an_assignment():
    # Compared directly, the substitution is unknown.
    assert api(f'[ "$({API} --jq .permission)" = admin ] || exit 1') is None


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # A failed call takes the else (and its output isn't an answer).
        (f'if P=$({API} --jq .permission); then [ "$P" = admin ] || exit 1; fi', False),
        (f'P=$({API} --jq .permission)\n[ -z "$P" ] && exit 0\n[ "$P" = admin ] || exit 1', True),
        # After `|| echo none` the output may be gh's error text and then none.
        (f'P=$({API} --jq .permission || echo none)\ncase "$P" in none|read) exit 1;; esac', False),
        # grep -w, -x, -i.
        (f"{API} --jq .permission | grep -qw rea || exit 1", True),
        (f"{API} --jq .permission | grep -qx rea || exit 1", True),
        (f"{API} --jq .permission | grep -qi READ || exit 1", False),
    ],
)
def test_api_details(script, expected):
    assert api(script) is expected


# --- functions and groups -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        "check() { exit 1; }\ncheck",
        'check() {\n  case "$A" in OWNER|MEMBER) return 0 ;; esac\n  return 1\n}\ncheck || exit 1',
        'function check { [ "$A" = OWNER ]; }\nif ! check; then exit 1; fi',
        'function check() {\n  [ "$1" = OWNER ] && return 0\n  echo "no"\n  exit 3\n}\ncheck "$A"\necho ok',
        # The function's last command is its status; under -e a failing call ends the script.
        'is_owner() { [ "$A" = OWNER ]; }\nis_owner\necho go',
        # $1 is the argument; locals are put back.
        'allowed() {\n  local who="$1"\n  [ "$who" = OWNER ]\n}\nallowed "$A" || exit 1',
        'pretend() { local A=OWNER; }\npretend\n[ "$A" = OWNER ] || exit 1',
        'set_one() { echo; }\nset_one OWNER\n[ "$1" = OWNER ] || exit 1',
        '{ [ "$A" = OWNER ] || [ "$A" = MEMBER ]; } || exit 1',
        '{\n  echo "checking"\n  [ "$A" = OWNER ]\n} >> "$GITHUB_STEP_SUMMARY" || exit 1',
        'if [ "$A" != OWNER ]; then exit 1; fi 2>&1',
        # The permission API inside a function.
        f'perm() {{ P=$({API} --jq .permission); [ "$P" = admin ]; }}\nperm || exit 1',
    ],
)
def test_functions_that_exit_for_strangers(script):
    assert fails(script, U=STRANGER) is True


@pytest.mark.parametrize(
    "script",
    [
        # Defined but never called.
        "check() { exit 1; }\necho go",
        # return ends the function, not the script.
        "check() { return 1; }\ncheck || echo no\necho go",
        "check() {\n  return 0\n  exit 1\n}\ncheck",
        # -e doesn't act inside a function called in a condition or before || ...
        'check() {\n  [ "$A" = OWNER ]\n  echo "the last command decides"\n}\ncheck || exit 1',
        "check() {\n  false\n  true\n}\nif check; then echo ok; else exit 1; fi",
        # ... nor inside a group before ||.
        "{ false; true; } || exit 1",
        # Unknown return status.
        "check() { return $CODE; }\ncheck || exit 1",
        'check() { return; }\n[ "$A" = OWNER ] || check || exit 1',
        # $1 is what was passed, not the caller's $1.
        'check() { [ "$1" = OWNER ]; }\ncheck OWNER || exit 1',
    ],
)
def test_functions_that_may_let_strangers_through(script):
    assert fails(script) is False


@pytest.mark.parametrize(
    "script",
    [
        "return 1",  # outside a function
        "local x=1",
        "f() { f; }\nf",  # too deep
        "f() ( exit 1 )\nf",  # a subshell body
        "function 1x { exit 1; }",
        "f() { local 'a b'; }\nf",
    ],
)
def test_function_forms_it_doesnt_follow(script):
    assert always_fails(script, {}) is False


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # return ends the function: nothing after it in the body runs, nor after it in a list.
        ("check() {\n  return 0\n  exit 1\n  echo skipped\n}\ncheck", False),
        ("check() { return 1 || exit 1; }\ncheck || true", False),
        # A negated call: -e doesn't act inside it.
        ("check() {\n  false\n  true\n}\n! check\necho go", False),
        # A group's last command: -e acts on it.
        ('{ [ "$A" = OWNER ]; }\necho go', True),
    ],
)
def test_more_functions(script, expected):
    assert fails(script) is expected


def test_return_outside_a_function_is_not_followed():
    assert api(f"P=$({API} --jq .permission)\nreturn 1") is None


# --- what a script writes to $GITHUB_OUTPUT ----------------------------------------------------


def outputs(script: str, **variables: object):
    return script_outputs(script, {"A": "NONE", "L": STRANGER, **variables})


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        (
            'case "$A" in\n  OWNER|MEMBER) echo "trusted=true" >> $GITHUB_OUTPUT ;;\n'
            '  *) echo "trusted=false" >> "$GITHUB_OUTPUT" ;;\nesac',
            [{"trusted": "false"}],
        ),
        (
            'if [ "$A" = OWNER ]; then ok=yes; else ok=no; fi\necho "ok=$ok" >> "${GITHUB_OUTPUT}"',
            [{"ok": "no"}],
        ),
        (
            '{\n  echo "a=1"\n  echo "b=$A"\n} >> "$GITHUB_OUTPUT"\necho c=3 >> $GITHUB_OUTPUT',
            [{"a": "1", "b": "NONE", "c": "3"}],
        ),
        ("printf 'x=%s\\n' \"$A\" >> $GITHUB_OUTPUT", [{"x": "NONE"}]),
        ("printf '%s\\n' \"x=$A\" >> $GITHUB_OUTPUT", [{"x": "NONE"}]),
        ("printf 'x=1\\n' >> $GITHUB_OUTPUT", [{"x": "1"}]),
        ('echo -n "x=1" >> $GITHUB_OUTPUT', [{"x": "1"}]),
        ('echo "x=1" >> $GITHUB_OUTPUT 2>&1', [{"x": "1"}]),
        ('echo "login=$L" >> $GITHUB_OUTPUT', [{"login": STRANGER}]),
        ('echo "x=$(date)" >> $GITHUB_OUTPUT', [{"x": UNKNOWN}]),
        # Each path where the script succeeds; `exit 0` ends one early.
        (
            '[ "$X" = y ] && { echo "go=1" >> "$GITHUB_OUTPUT"; exit 0; }\necho "go=0" >> "$GITHUB_OUTPUT"',
            [{"go": "1"}, {"go": "0"}],
        ),
        ('[ "$A" = OWNER ] || exit 0\necho go=1 >> $GITHUB_OUTPUT', [{}]),
        # A failing path writes nothing that counts.
        ('[ "$A" = OWNER ] || exit 1\necho go=1 >> $GITHUB_OUTPUT', []),
        # An empty line is fine; other output files don't count.
        ('echo "" >> $GITHUB_OUTPUT\necho "x=1" >> "$GITHUB_STEP_SUMMARY"', [{}]),
        # A function writing to the file.
        ('report() { echo "ok=$1" >> "$GITHUB_OUTPUT"; }\nreport no', [{"ok": "no"}]),
    ],
)
def test_script_outputs(script, expected):
    assert outputs(script) == expected


@pytest.mark.parametrize(
    "script",
    [
        'echo "x=1" | tee -a "$GITHUB_OUTPUT"',
        'OUT=$GITHUB_OUTPUT\necho "x=1" >> "$OUT"',
        'echo "x<<EOF" >> $GITHUB_OUTPUT',
        'echo -e "a=1\\nb=2" >> $GITHUB_OUTPUT',
        'echo "not an output" >> $GITHUB_OUTPUT',
        "printf '%s=%s\\n' x 1 >> $GITHUB_OUTPUT",
        'if true; then echo x=1; fi >> "$GITHUB_OUTPUT"',
        'echo "x=$(cat $GITHUB_OUTPUT)"',
        "for i in a; do echo x=1; done >> $GITHUB_OUTPUT\necho x >> $GITHUB_OUTPUT",
    ],
)
def test_script_outputs_it_cant_read(script):
    assert outputs(script) is None


def test_writes_in_a_group_stop_at_its_end():
    assert outputs('{ echo "a=1"; } >> "$GITHUB_OUTPUT"\necho "b=2"') == [{"a": "1"}]


# --- loops --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        "for x in a b c; do echo $x; done\nexit 1",
        'for role in OWNER MEMBER COLLABORATOR; do\n  [ "$A" = "$role" ] && exit 0\ndone\nexit 1',
        'ok=no\nfor role in OWNER MEMBER; do\n  if [ "$A" = "$role" ]; then ok=yes; break; fi\ndone\n'
        '[ "$ok" = yes ] || exit 1',
        # Unknown words: any number of rounds, but no round lets a stranger in.
        'ok=no\nfor role in $ALLOWED; do\n  [ "$L" = "octocat" ] && ok=yes\ndone\n[ "$ok" = yes ] || exit 1',
        'for f in *.txt; do echo "$f"; done\n[ "$A" = OWNER ] || exit 1',
        # while: the condition decides each round.
        'n=0\nwhile [ "$n" != 3 ]; do\n  n=x$n\n  [ "$n" = xxx0 ] && break\ndone\nexit 1',
        'while true; do\n  [ "$A" = OWNER ] && break\n  exit 1\ndone',
        'until [ "$A" = OWNER ]; do exit 1; done',
        # continue skips the rest of the round.
        "for x in a b; do\n  continue\n  exit 0\ndone\nexit 1",
        # A loop that reads lines: each line is unknown.
        'found=no\nwhile read -r line; do\n  [ "$line" = "$A" ] && found=yes\ndone < allowed.txt\n'
        '[ "$found" = yes ] && [ "$A" = OWNER ] || exit 1',
    ],
)
def test_loops_that_exit_for_strangers(script):
    assert fails(script) is True


@pytest.mark.parametrize(
    "script",
    [
        # A word list may hold the commenter's association.
        'ok=no\nfor role in $ALLOWED; do\n  [ "$A" = "$role" ] && ok=yes\ndone\n[ "$ok" = yes ] || exit 1',
        'for x in a b; do\n  [ "$A" = OWNER ] || break\ndone\necho go',
        'while read -r who; do\n  [ "$who" = "$L" ] && exit 0\ndone < owners.txt\nexit 1',
        # Zero rounds: the body never runs.
        "for x in $NOTHING; do exit 1; done",
        'while [ -n "$MORE" ]; do exit 1; done',
        # A counter: every round is a new state, so it never settles.
        'n=0\nwhile [ "$MORE" = yes ]; do n="x$n"; done\nexit 1',
        "break",
        "for x in a; do break 2; done",
        "for ((i = 0; i < 3; i++)); do exit 1; done",
    ],
)
def test_loops_that_may_let_strangers_through(script):
    assert fails(script) is False


def test_known_words_run_once_each():
    script = 'seen=\nfor x in a b; do seen="$seen$x"; done\n[ "$seen" = ab ] || exit 1\nexit 2'
    assert always_fails(script, {}) is True
    assert script_outputs('for x in a b; do echo "last=$x" >> $GITHUB_OUTPUT; done', {}) == [{"last": "b"}]


def test_a_loop_writing_to_the_output_file():
    script = 'for x in a b; do echo "x=$x"; done >> "$GITHUB_OUTPUT"'
    assert script_outputs(script, {}) == [{"x": "b"}]


# --- commands that set variables -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # read makes a variable unknown: a stale value would decide the check.
        ('A2=x\nread -r A2 < f || true\n[ "$A2" = x ] && exit 1\necho go', False),
        ('A2=x\nIFS=, read -r A2 B2 < f || true\n[ "$A2" = x ] && exit 1\necho go', False),
        ('REPLY=x\nread < f || true\n[ "$REPLY" = x ] && exit 1\necho go', False),
        # -p takes a value: it is no variable.
        ('A2=x\nread -p A2 -r B2 < f || true\n[ "$A2" = x ] || exit 0\nexit 1', True),
        # export/declare assign; -i and friends change the value.
        ('export X=OWNER\n[ "$X" = OWNER ] && exit 1', True),
        ('declare -r X="$A"\n[ "$X" = OWNER ] || exit 1', True),
        ('declare -l X=OWNER\n[ "$X" = OWNER ] && exit 1\necho go', False),
        ('export X\n[ "$A" = OWNER ] || exit 1', True),
        # unset empties it; printf -v makes it unknown.
        ('X=OWNER\nunset X\n[ -z "$X" ] && exit 1', True),
        ('X=OWNER\nprintf -v X "%s" "$A"\n[ "$X" = OWNER ] && exit 1\necho go', False),
        ("f() { exit 1; }\nunset -f f\nf\necho go", False),
    ],
)
def test_commands_that_set_variables(script, expected):
    assert fails(script) is expected


@pytest.mark.parametrize(
    "script",
    [
        "eval 'exit 1'",
        ". ./lib.sh\nexit 1",
        "shift\nexit 1",
        "let x=1\nexit 1",
        "getopts ab o\nexit 1",
        "read -a arr\nexit 1",
    ],
)
def test_commands_it_doesnt_follow(script):
    assert always_fails(script, {}) is False


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # A glob or a word that splits is no known word.
        ('for x in a*; do [ "$x" = "a*" ] || exit 0; done\nexit 1', False),
        ('V="a b"\nfor x in $V; do [ "$x" = "a b" ] || exit 0; done\nexit 1', False),
        # -e doesn't act in a while condition.
        ('while false; [ "$A" = OWNER ]; do exit 1; done\necho go', False),
    ],
)
def test_more_loops(script, expected):
    assert fails(script) is expected


@pytest.mark.parametrize(
    "script",
    ["break\necho x=1 >> $GITHUB_OUTPUT", "for x in a; do break 2; done\necho x=1 >> $GITHUB_OUTPUT"],
)
def test_break_outside_a_loop_is_not_followed(script):
    assert script_outputs(script, {}) is None


# --- arrays, process substitution, arithmetic ----------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        'roles=(OWNER MEMBER COLLABORATOR)\nok=no\nfor r in "${roles[@]}"; do\n'
        '  [ "$A" = "$r" ] && ok=yes\ndone\n[ "$ok" = yes ] || exit 1',
        'roles=(\n  OWNER\n  MEMBER\n)\n[[ " ${roles[*]} " == *" $A "* ]] || exit 1',
        'roles=(OWNER)\nroles+=(MEMBER)\n[ "${#roles[@]}" = 2 ] && [ "${roles[1]}" = MEMBER ] && exit 1',
        'roles=(OWNER)\n[ "$roles" = OWNER ] && exit 1',
        'declare -a roles=(OWNER)\n[ "${roles[0]}" = OWNER ] && exit 1',
        "f() {\n  local -a ok=(OWNER MEMBER)\n"
        '  for r in "${ok[@]}"; do [ "$A" = "$r" ] && return 0; done\n  return 1\n}\n'
        "f || exit 1",
        'more=(MEMBER)\nall=(OWNER "${more[@]}")\n[ "${all[1]}" = MEMBER ] && exit 1',
        # An element with a space is still one element.
        'names=("a b" c)\nfor n in "${names[@]}"; do [ "$n" = "a b" ] && exit 1; done',
        # x+=text appends.
        'x=OW\nx+=NER\n[ "$x" = OWNER ] && exit 1',
    ],
)
def test_arrays(script):
    assert fails(script) is True


@pytest.mark.parametrize(
    "script",
    [
        # Unknown arrays.
        'mapfile -t lines < <(gh api x)\nfor l in "${lines[@]}"; do [ "$l" = "$A" ] && exit 0; done\nexit 1',
        'lines=(a)\nmapfile -t lines < f\n[ "${lines[0]}" = a ] && exit 1\necho go',
        # -n takes a value: no array name; MAPFILE is set.
        'MAPFILE=(a)\nreadarray -n 5 -t < f\n[ "${MAPFILE[0]}" = a ] && exit 1\necho go',
        'while read -r who; do [ "$who" = "$L" ] && exit 0; done < <(gh api collaborators)\nexit 1',
        'roles=([admin]=1)\n[ "${roles[0]}" = "[admin]=1" ] && exit 1\necho go',
        'i=1\nroles=(a b)\n[ "${roles[$i]}" = b ] && exit 1',
        # (( )) decides nothing; when it assigns, its variables are unknown.
        "(( 1 )) && exit 1",
        'n=0\n(( n++ ))\n[ "$n" = 0 ] && exit 1\necho go',
        'n=0\n(( n += 2 ))\n[ "$n" = 0 ] && exit 1\necho go',
    ],
)
def test_arrays_that_may_let_someone_through(script):
    assert fails(script) is False


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ('n=0\n(( n > 1 ))\n[ "$n" = 0 ] || exit 0\nexit 1', True),  # a comparison assigns nothing
        ('x=a\n(( x == 1 )) || true\n[ "$x" = a ] || exit 0\nexit 1', True),
        ('a=(x)\n[ "${#a[*]}" = 1 ] || exit 0\nexit 1', True),
        ("a=(x)\n[ \"${a[5]}\" = '' ] || exit 0\nexit 1", True),
        ('s=one\n[ "${s[0]}" = one ] || exit 0\nexit 1', True),  # a plain variable is an array of one
        ("a=(x y)\n[ \"pre-${a[*]}\" = 'pre-x y' ] || exit 0\nexit 1", True),
    ],
)
def test_array_values(script, expected):
    assert always_fails(script, {}) is expected


def test_process_substitution_is_an_unknown_file():
    assert script_outputs("diff <(echo a) <(echo b) >/dev/null || true\necho x=1 >> $GITHUB_OUTPUT", {}) == [
        {"x": "1"}
    ]


# --- what a function prints: $(f ...) ----------------------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        'f() { echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo "$1"; }\nP=$(f OWNER)\n[ "$P" = OWNER ] && exit 1\necho go',
        "f() { printf %s a; printf '%s\\n' b; }\nP=$(f)\n[ \"$P\" = ab ] && exit 1\necho go",
        'f() { echo -n a; echo b; }\nP=$(f)\n[ "$P" = ab ] && exit 1\necho go',
        'f() { for r in a b; do printf %s "$r"; done; }\nP=$(f)\n[ "$P" = ab ] && exit 1\necho go',
        # What goes elsewhere isn't printed.
        'f() { echo no >&2; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo no > /tmp/x; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { { echo no; } >&2; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        "f() { if true; then echo no; fi >/dev/null; echo OWNER; }\nP=$(f)\n"
        '[ "$P" = OWNER ] && exit 1\necho go',
        'f() { sleep 1 >/dev/null 2>&1; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo x | grep -q x; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo "a=1" >> "$GITHUB_OUTPUT"; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        # Functions calling functions, and $(...) inside.
        'inner() { echo OWNER; }\nouter() { inner; }\nP=$(outer)\n[ "$P" = OWNER ] && exit 1\necho go',
        'inner() { echo OWNER; }\nouter() { local x; x=$(inner); echo "$x"; }\nP=$(outer)\n'
        '[ "$P" = OWNER ] && exit 1\necho go',
        # A login stays a login: none of the names written down.
        'f() { echo "$1"; }\nP=$(f "$L")\n[ "$P" = octocat ] && exit 0\nexit 1',
        # Its status is the function's; `set -e` isn't inherited inside $(...).
        "f() { false; }\nP=$(f) || exit 1\necho go",
        "f() { return 3; }\nP=$(f)\necho go",
        'f() { false; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        # $(...) is a subshell: the function's variables stay there.
        'f() { X=OWNER; echo hi; }\nX=no\nP=$(f)\n[ "$X" = no ] && exit 1\necho go',
    ],
)
def test_function_output(script):
    assert fails(script) is True


@pytest.mark.parametrize(
    "script",
    [
        # It may print anything.
        'f() { date; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo x | tr x y; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { sleep 1 2>&1; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { sleep 1 2>&1 >/dev/null; echo OWNER; }\nP=$(f)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo -e "a\\tb"; }\nP=$(f)\n[ "$P" = a ] || exit 1',
        # Not followed: exit inside $(...), or a substitution that starts with something else.
        "f() { exit 1; }\nP=$(f)\necho go",
        'P=$(echo OWNER)\n[ "$P" = OWNER ] && exit 1\necho go',
        'f() { echo OWNER; }\nP=$(X=1 g; f)\n[ "$P" = OWNER ] && exit 1\necho go',
        # `set -e` inside the function: a failed test ends the subshell, and the assignment fails.
        'f() { set -e; [ "$X" = y ]; echo hi; }\nif P=$(f); then exit 1; fi\necho go',
        # An assignment's status is its command substitution's.
        "if P=$(some command); then exit 1; fi\necho go",
    ],
)
def test_function_output_unknown(script):
    assert fails(script) is False


def test_arithmetic_in_an_assignment_succeeds():
    assert fails("if n=$((1 + 1)); then exit 1; fi\necho go") is True


def test_exit_inside_a_substitution_isnt_the_scripts():
    script = 'f() { echo "a=1" >> "$GITHUB_OUTPUT"; exit 0; }\nP=$(f)\nexit 1'
    assert script_outputs(script, {}) == []


def test_function_output_keeps_what_it_writes_to_github_output():
    script = 'f() { echo "a=1" >> "$GITHUB_OUTPUT"; echo hi; }\nP=$(f)\necho "p=$P" >> "$GITHUB_OUTPUT"'
    assert script_outputs(script, {}) == [{"a": "1", "p": "hi"}]


RETRY = """gh_retry() {
  local n=0 max=3
  while true; do
    if gh "$@"; then return 0; fi
    n=$((n+1))
    if [ "$n" -ge "$max" ]; then return 1; fi
    sleep $((n * 2))
  done
}
"""
PERM = "api repos/o/r/collaborators/$U/permission --jq .permission"


@pytest.mark.parametrize(
    "script",
    [
        'perm() { gh api "repos/o/r/collaborators/$1/permission" --jq .permission; }\n'
        'P=$(perm "$U")\ncase "$P" in admin|write) ;; *) exit 1;; esac',
        f'w() {{ gh "$@"; }}\nP=$(w {PERM})\n[ "$P" = admin ] || exit 1',
        f'{RETRY}P=$(gh_retry {PERM} 2>/dev/null)\ncase "$P" in admin|write|maintain) ;; *) exit 1;; esac',
        f'{RETRY}if P=$(gh_retry {PERM}); then\n  [ "$P" = admin ] || exit 1\nelse\n  exit 1\nfi',
        # "$@" is what the caller wrote: the function's own variables don't change it.
        f'w() {{ local U=octocat; gh "$@"; }}\nP=$(w {PERM})\n[ "$P" = admin ] || exit 1',
        f'w1() {{ gh "$@"; }}\nw2() {{ w1 "$@"; }}\nP=$(w2 {PERM})\n[ "$P" = admin ] || exit 1',
        # Something else printed first: the answer is still not admin.
        f'w() {{ echo calling; gh "$@"; }}\nP=$(w {PERM})\n[ "$P" = admin ] || exit 1',
        # The answer is printed on a line of its own.
        f'w() {{ gh "$@"; printf %s x; }}\nP=$(w {PERM})\ncase "$P" in nonex|readx) exit 0;; esac\nexit 1',
        # After another function returns, "$@" is this one's again.
        f'other() {{ :; }}\nw() {{ other x; gh "$@"; }}\nP=$(w {PERM})\n[ "$P" = admin ] || exit 1',
    ],
)
def test_api_through_functions(script):
    assert api(script) is True


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        # Only reports the answer.
        (f'w() {{ gh "$@"; }}\nP=$(w {PERM})\necho "p=$P" >> "$GITHUB_OUTPUT"', False),
        # A failed call prints its error body, then none.
        (f'w() {{ gh "$@"; }}\nP=$(w {PERM} || echo none)\ncase "$P" in none|read) exit 1;; esac', False),
        (f'{RETRY}set +e\nP=$(gh_retry {PERM})\ncase "$P" in none|read|"") exit 1;; esac', False),
        # Or nothing, when no answer came back.
        (f'w() {{ gh "$@"; }}\nset +e\nP=$(w {PERM})\n[ -z "$P" ] && exit 0\nexit 1', False),
        # Something that may print anything.
        (f'w() {{ date; gh "$@"; }}\nP=$(w {PERM})\n[ "$P" = admin ] || exit 1', False),
        # About someone else: not followed.
        (
            'w() { gh "$@"; }\nP=$(w api repos/o/r/collaborators/octocat/permission --jq .permission)\n'
            '[ "$P" = admin ] || exit 1',
            None,
        ),
    ],
)
def test_api_through_functions_details(script, expected):
    assert api(script) is expected


def test_a_script_nested_too_deep_is_not_followed():
    assert always_fails("if true; then\n" * 1500 + "exit 1\n" + "fi\n" * 1500, {}) is False
