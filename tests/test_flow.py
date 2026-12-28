"""Scripts in which a value still runs as code although it is in a variable: --fix must leave them."""

import pytest

from workflow_guard.expressions import find_expressions
from workflow_guard.quoting import in_shell

T = "${{ x }}"


def reasons(script):
    return [p.refusal(True) for p in in_shell(script, list(find_expressions(script)))]


CALCULATIONS = [
    '[[ "T" -gt 3 ]]',
    '[[ -v "T" ]] && echo',
    '[ -v "T" ]',
    "for ((i=0;i<T;i++)); do echo; done",
    "echo $[ T + 1 ]",
    "arr[T]=1",
    'N="T"\n(( N > 3 )) && echo',
    'N="T"\necho $((N+1))',
    'N="T"\necho $(( ${N} + 1 ))',
    'N="T"\nlet M=N+1',
    'N="T"\ndeclare -i M\nM=$N',
    'local -i N="T"',
    'N="T"\n[[ "$N" -gt 3 ]]',
    'N="T"\necho "${arr[$N]}"',
    'N="T"\necho "${A:N:2}"',
    'N="T"\necho "${!N}"',
    'N="T"\narr[$N]=1',
    'read -r N <<< "T"\necho $((N+1))',
    'f() { echo $(($1 + 1)); }\nf "T"',
    'unset "T"',
    'read -r "T"',
    'printf -v "T" a; echo $((A))',
]
RUNNERS = [
    'run() { eval "$*"; }\nrun "echo T"',
    'function run { bash -c "$1"; }\nrun "echo T"',
    'while read -r l; do eval "$l"; done <<< "T"',
    'echo "T" | while read -r l; do eval "$l"; done',
    'for c in "T"; do eval "$c"; done',
    'a=("T")\nfor c in "${a[@]}"; do eval "$c"; done',
    'read -r c <<< "T"\neval "$c"',
    'printf -v c %s "T"\neval "$c"',
    'set -- "T"\neval "$1"',
    'CMD="T"\n$CMD',
    'CMD="T"\n"$CMD" --version',
    'X="T"\nset -- "$X"\neval "$@"',
    'X=$(echo "T")\neval "$X"',
    'X="T"\nY=$(echo "$X" | tr a b)\nbash -c "$Y"',
    '{ echo "T"; } | bash',
    'if true; then echo "T"; fi | sh',
    '(echo "T") | bash',
    'PS4="T"\nset -x',
    'X="T"\necho "${X@P}"',
    'source <(echo "T")',
    'source /dev/stdin <<< "T"',
    'bash <(echo "T")',
    'bash <<< "T"',
    "bash -s <<EOF\necho T\nEOF",
    "psql \"$URL\" <<SQL\nselect 'T'\nSQL",
    "mysql db <<SQL\nT\nSQL",
    "sqlite3 app.db \"select 'T'\"",
    "mongosh --eval \"db.x('T')\"",
    "npx tsx -e \"f('T')\"",
    "ts-node -e \"f('T')\"",
    "R -e \"f('T')\"",
    'adb shell "echo T"',
    'git submodule foreach "echo T"',
    'git rebase --exec "echo T" main',
    'git -c alias.x="!echo T" x',
    'flock f -c "echo T"',
    'nix-shell --run "echo T"',
    'npm exec -c "echo T"',
    'tmux new -d "echo T"',
    'echo "* * * * * T" | crontab -',
    'SSH="ssh host"\n$SSH "echo T"',
    'make deploy TAG="T"',
    'echo "T" | xargs -I{} sh -c "echo {}"',
    'BASH_ENV="T" ./run',
    'trap "echo T" EXIT',
    'jq ".a == \\"T\\"" f',
    'gh api x --jq ".a == \\"T\\""',
    'yq -i ".tag = \\"T\\"" values.yaml',
]
FILES = [
    "tee run.sh <<EOF\necho T\nEOF",
    "cat <<EOF | tee run.sh\necho T\nEOF",
    "cat <<EOF | sudo tee /usr/local/bin/x > /dev/null\necho T\nEOF",
    "cat > release <<EOF\necho T\nEOF\nchmod +x release\n./release",
    'f=$(mktemp)\necho "T" > "$f"\nbash "$f"',
    'echo "X=T" > vars.env\n. ./vars.env',
    'echo "X=T" >> .env\nsource .env',
    'echo "T" > m.txt\neval "$(cat m.txt)"',
    'echo "T" > m.txt\nbash < m.txt',
    'echo "T" > m.txt\nbash m.txt',
    'X="T"\necho "$X" > run',
    'cat > main.go <<EOF\nvar x = "T"\nEOF',
    'cat > build.gradle <<EOF\nx = "T"\nEOF',
    'echo "echo T" > .git/hooks/pre-commit',
    'echo "T" > "${{ y }}"',
    '{ echo "T"; } > run',
]


@pytest.mark.parametrize("script", CALCULATIONS + RUNNERS + FILES)
def test_the_value_stays_where_it_is_seen(script):
    assert all(reasons(script.replace("T", T)))


@pytest.mark.parametrize(
    "script",
    [
        'echo "T" >> "$GITHUB_OUTPUT"',
        'echo "T" >> $GITHUB_STEP_SUMMARY; source ./env.sh',
        '{ echo "a=T"; } >> "$GITHUB_OUTPUT"',
        'echo "T" | base64 -d > "$RUNNER_TEMP/release.keystore"',
        "cat > ~/.npmrc <<EOF\n//registry.npmjs.org/:_authToken=T\nEOF\nnpm publish",
        'echo "T" >&2',
        'V="T"\nN=1\necho $((N + 1)) "$V"',
        'V="T"\nsed -i "s/a/b/" f\necho "$V"',
        'V="T"\necho "${V#v}" "${V%%-*}"',
        'fail() { echo "$1" >&2; exit 1; }\nfail "T"',
        'curl -sSL https://example.com/install.sh | bash\necho "T"',
        'curl -sSL https://example.com/install.sh | bash\nfor a in "T"; do echo "$a"; done',
        'echo "T" | while read -r l; do echo "$l"; done',
        'docker build --build-arg "V=T" .',
        "jq -n --arg t \"T\" '{text: $t}' | curl -d @- https://example.com",
        'gh release create "T" --notes "T" --title "T"',
        'git tag -a "T" -m "T" && git push origin "T"',
        'kubectl set image deploy/a a="T"',
        'python scripts/build.py --version "T"',
        '[ "T" -gt 3 ] && echo',
        'if [[ "T" == "a" ]]; then echo; fi',
        'node build.js "T" | tee out.log',
    ],
)
def test_ordinary_uses_are_fixed(script):
    assert not any(
        reasons(
            script.replace("T", T)
            .replace("GI${{ x }}HUB", "GITHUB")
            .replace("OU${{ x }}PU${{ x }}", "OUTPUT")
            .replace("S${{ x }}EP", "STEP")
            .replace("${{ x }}EMP", "TEMP")
        )
    )
