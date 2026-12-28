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
DETOURS = [
    'echo "T" > cmds.txt\ncat cmds.txt | bash',
    'echo "T" > n.txt\nN=$(cat n.txt)\necho $((N+1))',
    'echo "T" > run.txt\nmv run.txt run.sh\nbash run.sh',
    'echo "X=T" >> "$GITHUB_ENV"\nsource "$GITHUB_ENV"',
    'add() { echo "$1=$2" >> vars.env; }\nadd X "T"\nsource vars.env',
    'while read -r l; do echo "$l" >> vars.env; done <<< "T"\nsource vars.env',
    '[[ "T" =~ ^/x\\ (.*)$ ]]\nN="${BASH_REMATCH[1]}"\necho $((N+1))',
    '[[ "T" =~ ^/x\\ (.*)$ ]]\neval "${BASH_REMATCH[1]}"',
    'while IFS=\'=\' read -r k v; do declare "$k=$v"; done <<< "T"',
    'while read -r k; do printf -v "$k" x; done <<< "T"',
    'cut() { echo "${1:0:$2}"; }\ncut abc "T"',
    'read -r n <<< "T"\necho "${S:0:n}"',
    'read -r i <<< "T"\necho "${A[i]}"',
    'f() { S[$1]=1; }\nf "T"',
    'f() { [[ -v "$1" ]]; }\nf "T"',
    'export APP_X="T"\nenv | grep ^APP_ > app.env\nsource app.env',
    'export X="T"\nenvsubst < t.txt > run.sh\nbash run.sh',
    'N="T"\nA[N]=1',
    'N="T"\n[[ N -gt 3 ]]',
    'declare -n r="T"',
    'P="T"\neval "${!P}"',
    'echo "T"\neval "$_"',
    'exec > run.sh\necho "T"\nX="T"',
    'echo "T" | dd of=run.sh',
    'echo "T" > p.txt\nsed -f p.txt f',
    'X="T"\nprintenv X | bash',
    'X="T" python3 -c \'import os; os.system(os.environ["X"])\'',
    'timeout 5 $SHELL -c "echo T"',
    'echo "RUN echo T" | docker build -f - .',
    'npx concurrently "echo T"',
    'echo "{\\"scripts\\": {\\"a\\": \\"T\\"}}" > package.json',
    'A=("T")\necho $((A[0]+1))',
    'L=()\nL+=("T")\necho $((L[0]+1))',
    'A=("T")\n[[ ${A[0]} -gt 3 ]]',
    '[[ -n x &&\n5 -ge "T" ]]',
    '$(echo "T")',
    'f() { echo "${@:$1:1}"; }\nf "T"',
    'N="T"\necho "${A[${N}]}"',
    'echo "T" | sudo -u app tee run.sh\nbash run.sh',
    'echo "T" | nice -n 5 tee run',
    'echo "T" | install -m 755 /dev/stdin deploy\n./deploy',
    'echo "T" | cp /dev/stdin run.sh',
    'echo "T" | sort -o run.sh',
    'export CMD="T"\nawk \'BEGIN{system(ENVIRON["CMD"])}\'',
    'echo "T" > jobs.txt\ncrontab jobs.txt',
    'echo "T" > play.yaml\nansible-playbook play.yaml',
    'clickhouse client --query "T"',
    'V1="T"\nV2="$V1 a"\nV3="$V2 b"\nbash -c "$V3"',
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


@pytest.mark.parametrize("script", CALCULATIONS + RUNNERS + DETOURS + FILES)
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
        'V="T"\ni=0\nwhile [ $i -lt 3 ]; do i=$((i + 1)); echo "$V"; done',
        'V="T"\necho "${V:0:7}" "${V:-x}" "${#V}"',
        'V="T"\nif [[ $# -gt 1 && ${#V} -gt 5 ]]; then echo; fi',
        'git -c user.name=x -c user.email=y commit -m "T"',
        '[[ "T" == *fix* || "T" =~ ^h ]] && echo',
        'find . -name "T" -print',
        'echo "T" > notes.md\ncp notes.md dist/',
        '[[ -n "T" &&\n  "T" != a ]] && echo',
        'echo "T" > notes.md\ngh release create v1 -F notes.md',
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
