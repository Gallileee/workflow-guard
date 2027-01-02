"""What a job needs (permissions.py), and WG002's and WG003's advice."""

import io
import textwrap

import pytest

from workflow_guard.api import CALLS
from workflow_guard.calls import link_local_calls
from workflow_guard.cli import run
from workflow_guard.permissions import SCOPES, needs_of, text_of
from workflow_guard.rules import _repo_file, check
from workflow_guard.token_commands import pushing_file, route_needs
from workflow_guard.token_uses import ACTIONS, GH, SETUP, TOKENLESS
from workflow_guard.workflow import Workflow

TOKEN = "${{ github.token }}"
SECRET = "${{ secrets.GITHUB_TOKEN }}"


def workflow(steps, on="push", job="", top=""):
    steps = textwrap.indent(textwrap.dedent(steps).strip("\n"), "      ")
    return f"on: {on}\n{top}jobs:\n  a:\n    runs-on: ubuntu-latest\n{job}    steps:\n{steps}\n"


def needs(steps, **more):
    return needs_of(Workflow.parse(workflow(steps, **more)), "a")


def scopes(steps, **more):
    found = needs(steps, **more)
    assert not found.unknown, found.unknown
    return text_of(found.scopes)


def unknown(steps, **more):
    found = needs(steps, **more)
    assert found.unknown, text_of(found.scopes)
    return found.unknown[0][1]


def script(js, on="push", token=""):
    given = f"\n    github-token: {token}" if token else ""
    body = textwrap.indent(textwrap.dedent(js).strip("\n"), "      ")
    return f"- uses: actions/github-script@v8\n  with:{given}\n    script: |\n{body}\n"


# --- the tables ---


def test_the_tables_are_sound():
    assert not SETUP & TOKENLESS and not (SETUP | TOKENLESS) & set(ACTIONS)
    assert all(name == name.lower() for name in (*SETUP, *TOKENLESS, *ACTIONS))
    for wanted in GH.values():
        for each in wanted.split():
            scope, level = each.split(":")
            assert scope in SCOPES and level in ("read", "write")
    for line in CALLS.splitlines():
        name, method, route, wanted = line.split()
        assert route.startswith("/repos/{}/{}")
        for each in wanted.replace("|", ",").split(","):
            assert wanted == "-" or each.split(":")[0] in SCOPES


# --- actions ---


@pytest.mark.parametrize(
    ("step", "expected"),
    [
        ("- uses: actions/checkout@v7", "contents: read"),
        ("- uses: actions/checkout@v7\n  with: {token: '${{ secrets.PAT }}'}", "{}"),
        ("- uses: Actions/Setup-Node@v7", "{}"),
        ("- uses: softprops/action-gh-release@v3", "contents: write"),
        ("- uses: softprops/action-gh-release@v3\n  with: {token: '${{ secrets.PAT }}'}", "{}"),
        ("- uses: softprops/action-gh-release@v3\n  with: {token: '${{ secrets.PAT || github.token }}'}", "contents: write"),
        ("- uses: softprops/action-gh-release@v3\n  with: {discussion_category_name: News}", "contents: write, discussions: write"),
        ("- uses: actions/stale@v10", "actions: write, issues: write, pull-requests: write"),
        ("- uses: actions/stale@v10\n  with: {delete-branch: true}", "actions: write, contents: write, issues: write, pull-requests: write"),
        ("- uses: actions/download-artifact@v8", "{}"),
        (f"- uses: actions/download-artifact@v8\n  with: {{run-id: 1, github-token: '{TOKEN}'}}", "actions: read"),
        ("- uses: aws-actions/configure-aws-credentials@v6\n  with: {role-to-assume: x}", "id-token: write"),
        ("- uses: aws-actions/configure-aws-credentials@v6\n  with: {aws-access-key-id: x, role-to-assume: x}", "{}"),
        ("- uses: pypa/gh-action-pypi-publish@v1", "id-token: write"),
        ("- uses: pypa/gh-action-pypi-publish@v1\n  with: {password: '${{ secrets.PYPI }}'}", "{}"),
        (f"- uses: docker/login-action@v4\n  with: {{registry: ghcr.io, password: '{SECRET}'}}", "packages: write"),
        ("- uses: docker/login-action@v4\n  with: {username: x, password: '${{ secrets.HUB }}'}", "{}"),
        (f"- uses: goreleaser/goreleaser-action@v7\n  env: {{GITHUB_TOKEN: '{SECRET}'}}", "contents: write"),
        ("- uses: goreleaser/goreleaser-action@v7\n  env: {GITHUB_TOKEN: '${{ secrets.PAT }}'}", "{}"),
        ("- uses: docker://alpine:3", "{}"),
        (f"- uses: docker/login-action@v4\n  with: {{registry: 'https://ghcr.io/', password: '{SECRET}'}}", "packages: write"),
        (f"- uses: docker/login-action@v4\n  with: {{registry-auth: 'password: {SECRET}'}}", "packages: write"),
        ("- uses: gradle/actions/setup-gradle@v5", "{}"),
        ("- uses: gradle/actions/setup-gradle@v5\n  with: {dependency-graph: generate-and-submit}", "contents: write"),
        ("- uses: gradle/actions/setup-gradle@v5\n  with: {add-job-summary-as-pr-comment: always}", "pull-requests: write"),
        ("- uses: aquasecurity/trivy-action@v1\n  with: {format: github}", "contents: write"),
    ],
)  # fmt: skip
def test_an_action_needs_what_its_table_says(step, expected):
    assert scopes(step) == expected


def test_a_pull_request_an_issue_or_both():
    step = "- uses: peter-evans/create-or-update-comment@v5"
    assert scopes(step, on="[pull_request, workflow_dispatch]") == "pull-requests: write"
    assert scopes(step, on="[issues, schedule]") == "issues: write"
    assert scopes(step, on="issue_comment") == "issues: write, pull-requests: write"
    assert scopes(step, on="push") == "issues: write, pull-requests: write"


@pytest.mark.parametrize(
    "step",
    [
        "- uses: some/action@v1",
        f"- uses: crate-ci/typos@v1\n  env: {{X: '{TOKEN}'}}",
        f"- uses: crate-ci/typos@v1\n  with: {{x: '{SECRET}'}}",
        "- uses: crate-ci/typos@v1\n  with: {x: '${{ toJSON(secrets) }}'}",
        "- uses: crate-ci/typos@v1\n  with: {x: '${{ toJSON(github) }}'}",
        "- uses: crate-ci/typos@v1\n  with: {x: '${{ secrets[matrix.name] }}'}",
        "- uses: ./.github/actions/x",
        f"- uses: docker://alpine:3\n  env: {{X: '{TOKEN}'}}",
    ],
)
def test_an_action_that_may_do_anything_is_unknown(step):
    assert unknown(step)


def test_a_token_in_the_environment_of_the_job_reaches_every_step():
    job = f"    env: {{TOKEN: '{TOKEN}'}}\n"
    assert unknown("- uses: crate-ci/typos@v1", job=job)
    assert unknown("- run: make", job=job)
    assert scopes("- uses: crate-ci/typos@v1\n  env: {TOKEN: ''}", job=job) == "{}"
    assert unknown("- run: make\n  env: {OTHER: '${{ env.TOKEN }}'}", job=job.replace("TOKEN:", "token:"))


# --- actions/github-script ---


@pytest.mark.parametrize(
    ("js", "expected"),
    [
        ("await github.rest.issues.createLabel({})", "issues: write, pull-requests: write"),
        ("github.issues.get({})", "issues: read"),
        ("github.rest.repos.createRelease({})", "contents: write"),
        ("const p = await github.paginate(github.rest.pulls.listFiles, {})", "pull-requests: read"),
        (
            "for await (const p of github.paginate.iterator(github.rest.issues.listForRepo, {})) {}",
            "issues: read",
        ),
        ("github.paginate(github.rest.pulls.list.endpoint.merge({}))", "pull-requests: read"),
        ("const o = github.rest.pulls.list.endpoint.merge({}); github.paginate(o)", "pull-requests: read"),
        ("github.request('POST /repos/{owner}/{repo}/statuses/{sha}', {})", "statuses: write"),
        ("github.request(`GET /repos/${o}/${r}/deployments`)", "deployments: read"),
        ("github.request('DELETE /repos/${{ github.repository }}/git/refs/heads/x')", "contents: write"),
        ("core.info(`${(await github.rest.checks.create({})).data}`)", "checks: write"),
        ("github.rest.users.getByUsername({})", "{}"),
        ("github.rest.repos.getCollaboratorPermissionLevel({})", "{}"),
        ("github.rest.packages.deletePackageVersionForOrg({})", "packages: write"),
        ("// github is great\ncore.info('see github.com, github.rest'); context.github = 1", "{}"),
        ("core.getIDToken()", "id-token: write"),
    ],
)
def test_a_github_script_needs_what_its_calls_do(js, expected):
    assert scopes(script(js)) == expected


@pytest.mark.parametrize(
    "js",
    [
        "github.graphql(`query {}`)",
        "const { rest } = github",
        "const g = github; g.rest.issues.create({})",
        "helper({ github })",
        "github.rest.issues.somethingNew({})",
        "github.rest.issues[name]({})",
        "github.request(route)",
        "github.request('GET /graphql')",
        "require('./x.js')({ github })",
        "getOctokit(core.getInput('github-token')).rest.pulls.merge({})",
        "exec.exec('x', [], { env: { T: process.env['INPUT_GITHUB-TOKEN'] } })",
        "const a = 'unclosed\ngithub.rest.issues.create({})",
    ],
)
def test_a_github_script_that_isnt_followed_is_unknown(js):
    assert unknown(script(js))


def test_another_token_in_a_github_script_needs_nothing():
    js = "github.rest.issues.create({})"
    assert scopes(script(js, token="${{ secrets.PAT }}")) == "{}"
    assert scopes(script(js, token="${{ steps.app.outputs.token }}")) == "{}"
    assert scopes(script(js, token=SECRET)) == "issues: write"


def test_a_token_a_script_reads_itself_is_unknown():
    step = script("const g = getOctokit(process.env.T)") + f"  env: {{T: '{TOKEN}'}}\n"
    assert unknown(step)
    assert unknown(script("run('${{ github.token }}')"))


def test_a_comment_on_something_the_script_picks_itself_may_be_on_either():
    js = "github.rest.issues.createComment({ issue_number: {}, body })"
    assert (
        scopes(script(js.replace("{}", "context.issue.number")), on="pull_request") == "pull-requests: write"
    )
    assert scopes(script(js.replace("{}", "42")), on="pull_request") == "issues: write, pull-requests: write"


def test_signing_in_needs_an_oidc_token():
    kept = "- uses: actions/checkout@v7\n  with: {persist-credentials: false}\n"
    for command in ("npm publish --access public", "uv publish", "yarn npm publish", "cosign sign x"):
        assert scopes(f"{kept}- run: {command}") == "contents: read, id-token: write", command
    step = "- run: ./x\n  env: {NPM_CONFIG_PROVENANCE: 'true'}"
    assert scopes(step) == "id-token: write"
    assert scopes("- uses: changesets/action@v1\n  with: {publish: x}") == (
        "contents: write, id-token: write, pull-requests: write"
    )
    # with write-all a program could sign in now, so it has to be known
    assert unknown("- run: ./x", top="permissions: write-all\n")
    assert scopes("- run: npx tsc", top="permissions: write-all\n") == "{}"


def test_what_an_earlier_step_left_behind():
    push, create = "- run: git push", "- run: gh release create v1"
    assert scopes(push) == scopes(create) == "{}"
    login = f'- run: echo "{TOKEN}" | gh auth login --with-token\n'
    assert scopes(login + create) == "contents: write"
    login = f"- run: gh auth login --with-token <<< \"$T\"\n  env: {{T: '{TOKEN}'}}\n"
    assert scopes(login + create) == "contents: write"
    for command in (
        f"git remote set-url origin https://x:{TOKEN}@github.com/o/r",
        f"git config --global url.https://x:{TOKEN}@github.com/.insteadOf https://github.com/",
        f"git clone https://x:{TOKEN}@github.com/o/r",
        f"GH_TOKEN={TOKEN} gh auth setup-git",
    ):
        assert scopes(f"- run: '{command}'\n{push}") == "contents: write", command
    assert unknown(f'- run: echo "T={TOKEN}" >> $GITHUB_ENV\n{create}')
    assert unknown("- run: echo", job=f"    strategy: {{matrix: {{t: ['{TOKEN}']}}}}\n")


# --- run: ---


def test_a_script_without_the_token_needs_nothing():
    assert scopes("- run: gh pr merge && curl https://api.github.com/repos/a/b && ./anything.sh") == "{}"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('gh release upload "$TAG" dist/*', "contents: write"),
        ("gh pr comment 1 -b x || true", "contents: read, pull-requests: write"),
        ('if ! gh issue list --search "x"; then echo no; fi', "contents: read, issues: read"),
        ("N=$(gh issue create -t x)", "contents: read, issues: write"),
        ('gh api "repos/$GITHUB_REPOSITORY/issues/$N/comments" -f body=x', "issues: write, pull-requests: write"),
        ("gh api repos/${{ github.repository }}/actions/runs --jq .x", "actions: read"),
        ("gh api -X DELETE /repos/o/r/actions/caches/$ID", "actions: write"),
        ("gh api --method=PATCH repos/{owner}/{repo}/releases/5 -F draft=false", "contents: write"),
        ('curl -H "Authorization: Bearer $GH_TOKEN" https://api.github.com/repos/o/r/pulls', "pull-requests: read"),
        ('curl -XPOST -d "{}" "https://api.github.com/repos/$GITHUB_REPOSITORY/dispatches"', "contents: write"),
        ('curl --data-binary @f "https://uploads.github.com/repos/o/r/releases/1/assets?name=f"', "contents: write"),
        ("curl -fsSL https://example.com/x | tar x", "{}"),
        ('echo "$GH_TOKEN" | docker login ghcr.io -u x --password-stdin', "packages: write"),
        ("git push https://x:$GH_TOKEN@github.com/o/r HEAD:gh-pages", "contents: write"),
        ("echo hi; exit 0", "{}"),
        ('case "$X" in\n  release*|deploy) echo x ;;\n  *[!a-z]*) echo y ;;\nesac', "{}"),
        ("gh auth setup-git\ngit push", "contents: write"),
        ("find . -name x -exec gh release upload v1 {} \\;", "contents: write"),
        ("gh api repos/o/r/issues/5/comments -fbody=hi", "issues: write, pull-requests: write"),
        ("gh api -X=POST repos/o/r/issues/5/comments", "issues: write, pull-requests: write"),
        ("curl -sd '{}' https://api.github.com/repos/o/r/issues/5/comments", "issues: write, pull-requests: write"),
        ("curl -d@f api.github.com/repos/o/r/issues/5/comments", "issues: write, pull-requests: write"),
        ("curl -sSfX DELETE https://api.github.com/repos/o/r/releases/5", "contents: write"),
        ("wget --post-data=x https://api.github.com/repos/o/r/releases", "contents: write"),
        ("gh api -X DELETE /orgs/o/packages/container/x/versions/5", "packages: write"),
        ("gh pr list --json number,statusCheckRollup", "actions: read, checks: read, contents: read, pull-requests: read, statuses: read"),
        ("gh release create v1 --discussion-category News", "contents: write, discussions: write"),
    ],
)  # fmt: skip
def test_a_script_with_the_token_needs_what_its_commands_do(command, expected):
    body = textwrap.indent(command, "    ")
    assert scopes(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: |\n{body}") == expected


@pytest.mark.parametrize(
    "command",
    [
        "make release",
        "node x.js",
        "timeout -k 30s 2m pwsh x.ps1",
        "find . | xargs -n1 ./x.sh",
        "gh api graphql -f query=x",
        "gh api $ROUTE",
        "gh extension install x/y",
        "gh $COMMAND",
        'curl -H "Authorization: $GH_TOKEN" https://example.com',
        "$TOOL x",
        "echo 'unclosed",
        'echo "GH_TOKEN=$GH_TOKEN" >> $GITHUB_ENV',
        'echo "t=$GH_TOKEN" >> "$GITHUB_OUTPUT"',
        '{\n      echo "machine github.com password $GH_TOKEN"\n    } > ~/.netrc',
        "cat <<EOF > ~/.npmrc\n    //npm.pkg.github.com/:_authToken=$GH_TOKEN\n    EOF",
        "find . -exec ./x.sh {} \\;",
        "docker run -e GH_TOKEN renovate/renovate",
        "docker build --secret id=GH_TOKEN .",
        "awk 'BEGIN{system(\"gh release upload\")}'",
        "alias x=gh; x release create y",
        'echo "T=$GH_TOKEN" | tee -a "$GITHUB_ENV"',
        'X="$GH_TOKEN"; echo "T=$X" >> $GITHUB_ENV',
        '(echo "T=$GH_TOKEN") >> $GITHUB_ENV',
        'put() { echo "$1=$2" >> $GITHUB_ENV; }; put T "$GH_TOKEN"',
        "env | grep GH_ >> $GITHUB_ENV",
        'echo "::set-output name=t::$GH_TOKEN"',
        'A=$(printf "x:%s" "$GH_TOKEN" | base64); git config http.extraheader "AUTHORIZATION: basic $A"',
        'sed -i "s/@@/$GH_TOKEN/" .netrc',
        "npm config set //npm.pkg.github.com/:_authToken $GH_TOKEN",
        "x=`node y.js`",
        "bash <(curl x)",
    ],
)
def test_a_script_that_may_do_anything_with_the_token_is_unknown(command):
    assert unknown(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: |\n    {command}")


def test_a_token_pasted_into_the_script_counts_too():
    assert scopes(f"- run: GH_TOKEN={TOKEN} gh release view x") == "contents: read"
    assert unknown(f"- run: node x.js --token {TOKEN}")


@pytest.mark.parametrize("shell", ["pwsh", "python", "'msys2 {0}'"])
def test_another_shell_with_the_token_is_unknown(shell):
    step = f"- run: x\n  env: {{T: '{TOKEN}'}}\n"
    assert unknown(step + f"  shell: {shell}")
    assert unknown(step, job=f"    defaults: {{run: {{shell: {shell}}}}}\n")
    assert scopes(f"- run: x\n  shell: {shell}") == "{}"


# --- git's credentials ---

CHECKOUT = "- uses: actions/checkout@v7\n"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("git push", "contents: write"),
        ("git -c a.b=c push origin x", "contents: write"),
        ("git fetch --tags", "contents: read"),
        ("npm ci && cargo build --release && npx tsc -p . && python -m pytest", "contents: read"),
        ("git subtree push --prefix dist origin gh-pages", "contents: write"),
        ("git lfs push origin main", "contents: write"),
        ("git --git-dir d/.git --work-tree d push", "contents: write"),
        ("git submodule foreach git push", "contents: write"),
        ("find . -execdir git push \\;", "contents: write"),
        ("sh -c 'git push'", "contents: write"),
        ("bash <<EOF\n    git push\n    EOF", "contents: write"),
        ("cmake --build . --config Release", "contents: read"),
        ("npm publish", "contents: read, id-token: write"),
        ("NODE=1 yarn publish", "contents: read, id-token: write"),
    ],
)
def test_the_checkouts_token(command, expected):
    assert scopes(f"{CHECKOUT}- run: |\n    {command}") == expected


def test_npm_with_a_token_of_its_own_signs_nothing():
    step = CHECKOUT + "- run: npm publish\n  env: {NODE_AUTH_TOKEN: '${{ secrets.NPM }}'}"
    assert scopes(step) == "contents: read"


MAY_PUSH = [
    *(
        "npm run deploy",
        "npx gh-pages -d x",
        "make release",
        "pnpm changeset",
        "make",
        "node x.js",
        "nobody-knows",
    ),
    *(
        "poetry run semantic-release publish",
        "uv run mkdocs gh-deploy --force",
        "cargo release --execute patch",
    ),
    *(
        "cargo workspaces publish",
        "go run ./cmd/release",
        "cargo run -p xtask release",
        "tox -e docs",
        "npm version 1",
    ),
    *(
        "bazel run //:deploy",
        "./gradlew release",
        "./mvnw -B release:prepare",
        "gradle publish",
        "lerna version",
    ),
    *(
        "CMD='git push'; $CMD",
        'a=(git push); "${a[@]}"',
        "alias gp='git push'; gp",
        "git config alias.p push",
    ),
    *(
        'try() { "$@"; }; try git push origin main',
        "echo git push | sh",
        "ghp-import -p",
        "mike set-default --push",
    ),
    *(
        "git extras release",
        "git flow release publish",
        "docker run -v .:/x alpine/git push",
        "npx np",
        "sh x.sh",
    ),
    *(
        "cat <<EOF > a.sh\n    git push\n    EOF\n    bash a.sh",
        "python -c 'os.system(\"git push\")'",
    ),
]


@pytest.mark.parametrize("command", MAY_PUSH)
def test_a_command_that_may_push_is_unknown(command):
    command = f"|\n    {command}"
    assert unknown(f"{CHECKOUT}- run: {command}")
    kept = CHECKOUT + "  with: {persist-credentials: false}\n"
    assert scopes(f"{kept}- run: {command}") == "contents: read"


def test_git_in_another_language():
    push = "- shell: python\n  run: subprocess.run(['git', 'push', 'origin'])"
    assert scopes(CHECKOUT + push) == "contents: write"
    assert scopes(CHECKOUT + script("await exec.exec('git', ['push'])")) == "contents: write"


# --- files, local actions and reusable workflows ---


def repository(tmp_path, files):
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")
    _repo_file.cache_clear()
    pushing_file.cache_clear()
    paths = [*tmp_path.glob(".github/workflows/*.yml"), *tmp_path.glob(".github/actions/*/action.yml")]
    files = {path.relative_to(tmp_path).as_posix(): Workflow.load(path) for path in paths}
    link_local_calls(list(files.values()))
    return files[".github/workflows/ci.yml"]


def test_files_of_the_repository_are_read(tmp_path):
    steps = CHECKOUT + "- run: ./ok.sh\n- run: node tools/a.mjs\n- run: npm run site\n"
    files = {
        ".github/workflows/ci.yml": workflow(steps),
        "ok.sh": "echo release",
        "tools/a.mjs": "console.log(1)",
        "Makefile": "all:\n\ttsc\n",
        "sub/b.sh": "tsc",
        "sub/package.json": '{"scripts": {"deploy": "vite build"}}',
        "package.json": '{"scripts": {"site": "vite build", "prepare": "husky"}}',
    }
    wf = repository(tmp_path, files)
    assert text_of(needs_of(wf, "a").scopes) == "contents: read" and not needs_of(wf, "a").unknown
    more = "- run: make\n- run: ./b.sh && npm run deploy\n  working-directory: sub\n- run: cd sub && ./b.sh\n"
    files[".github/workflows/ci.yml"] = workflow(steps + more)
    assert not needs_of(repository(tmp_path, files), "a").unknown
    files["package.json"] = '{"scripts": {"site": "vite build", "deploy": "gh-pages -d x"}}'
    files |= {
        "push.sh": "git add . && git push",
        "calls.sh": "#!/bin/bash\n./push.sh",
        "docs.sh": "mkdocs gh-deploy",
        "x.py": "subprocess.run(['git', 'push'])",
        "p/package.json": '{"scripts": {"build": "tsc", "postbuild": "git push"}}',
        "p/Makefile": "docs:\n\tgit push",
    }
    for extra in ("./missing.sh", "npm run deploy", "./docs.sh", "cd nowhere && ./x.sh"):
        files[".github/workflows/ci.yml"] = workflow(f"{steps}- run: {extra}\n")
        assert needs_of(repository(tmp_path, files), "a").unknown, extra
    for extra in ("make docs", "./b.sh"):
        files[".github/workflows/ci.yml"] = workflow(f"{steps}- run: {extra}\n  working-directory: p\n")
        assert needs_of(repository(tmp_path, files), "a").unknown, extra
    for extra in ("bash push.sh", "./calls.sh", "python x.py", "npm run build\n  working-directory: p"):
        files[".github/workflows/ci.yml"] = workflow(f"{CHECKOUT}- run: {extra}\n")
        found = needs_of(repository(tmp_path, files), "a")
        assert text_of(found.scopes) == "contents: write" and not found.unknown, extra


HARMLESS = {
    "Makefile": "all:\n\ttsc\n",
    "x.sh": "tsc",
    "s.js": "module.exports = () => 1",
    "a.py": "import lib",
}


@pytest.mark.parametrize(
    "command",
    [
        *(
            "make",
            "make -C docs html",
            "python a.py",
            "npm run build --if-present",
            "source .venv/bin/activate",
        ),
        *(
            ". ~/.cargo/env",
            "trap 'rm -f x' EXIT",
            'eval "$(ssh-agent -s)"',
            "vendor/bin/phpunit",
            "cargo +nightly fmt",
        ),
        *(
            "curl -LsSf https://astral.sh/uv/install.sh | sh",
            "node --test test/",
            "./gradlew build",
            "corepack enable",
        ),
        *(
            "x() { x; }; ./x.sh",
            "make docs && git status",
            "mkdocs build",
            "cmake --build b --config Release",
        ),
    ],
)
def test_a_project_in_which_nothing_pushes(tmp_path, command):
    files = {".github/workflows/ci.yml": workflow(f"{CHECKOUT}- run: |\n    {command}\n"), **HARMLESS}
    files["package.json"] = '{"scripts": {"prepare": "husky"}}'
    found = needs_of(repository(tmp_path, files), "a")
    assert not found.unknown and text_of(found.scopes) == "contents: read"


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("make release", {}),
        ("make all", {"scripts/r.py": "run(['git', 'push'])"}),
        ("make all", {"release.mk": "x:\n\tgit push"}),
        ("python a.py", {"lib.py": "subprocess.run('git push', shell=True)"}),
        ("node s.js", {"lib/g.mjs": "import git from 'simple-git'"}),
        ("tox", {"r.py": "os.system('git push')"}),
        ("bundle exec rake build", {"Rakefile": "require 'bundler/gem_tasks'"}),
        ("cd docs && make all", {"docs/Makefile": "all:\n\tgit push"}),
        ("make --directory=docs all", {"docs/Makefile": "all:\n\tgit push"}),
        ("cd $X && ./x.sh", {}),
        ("./deploy", {"deploy": "make rel", "rel.mk": "rel:\n\tgit push"}),
        ("corepack yarn deploy", {}),
        ("nix develop -c make release", {}),
        ("nvm exec 18 npm run release", {}),
        ("rustup run stable cargo release", {}),
        ("coverage run release.py", {}),
        ("cmake --build b --target deploy-docs", {}),
        ("ninja push-docs", {}),
        ("dart pub global run x", {}),
        ("pkgdown::deploy_to_branch()\n  shell: Rscript {0}", {}),
        ("docker compose run app make x", {}),
        ("./gradlew final", {}),
        ("Rscript -e 'pkgdown::deploy_to_branch()'", {}),
    ],
)
def test_a_project_in_which_something_may_push(tmp_path, command, files):
    files = {".github/workflows/ci.yml": workflow(f"{CHECKOUT}- run: {command}\n"), **HARMLESS, **files}
    assert needs_of(repository(tmp_path, files), "a").unknown


@pytest.mark.parametrize(
    ("command", "files"),
    [
        ("cd docs && npm run deploy", {"docs/package.json": '{"scripts": {"deploy": "git push"}}'}),
        ("cd $GITHUB_WORKSPACE/docs && ./x.sh", {"docs/x.sh": "git push"}),
        ("find . -exec echo {} \\; -exec git push \\;", {}),
    ],
)
def test_the_file_in_the_folder_the_script_goes_to(tmp_path, command, files):
    root = {"package.json": '{"scripts": {"deploy": "tsc"}}'}
    files = {
        ".github/workflows/ci.yml": workflow(f"{CHECKOUT}- run: {command}\n"),
        **HARMLESS,
        **root,
        **files,
    }
    found = needs_of(repository(tmp_path, files), "a")
    assert not found.unknown and text_of(found.scopes) == "contents: write"


@pytest.mark.parametrize("shell", ["pwsh", "cmd"])
def test_commands_in_powershell_and_cmd(tmp_path, shell):
    files = {"package.json": '{"scripts": {"r": "git push", "t": "tsc"}}', **HARMLESS}
    for command, expected in (
        ("npm run r", "contents: write"),
        ("npm run t", "contents: read"),
        ("make release", None),
    ):
        step = f"{CHECKOUT}- shell: {shell}\n  run: |\n    echo hi\n    {command}\n"
        found = needs_of(repository(tmp_path, {".github/workflows/ci.yml": workflow(step), **files}), "a")
        assert (None if found.unknown else text_of(found.scopes)) == expected


def test_files_that_call_themselves_end(tmp_path):
    files = {
        ".github/workflows/ci.yml": workflow(
            CHECKOUT + "- run: ./x.sh && npm run a\n" + script("require('./s.js')({ github })")
        ),
        "x.sh": "./x.sh a\n" * 40,
        "package.json": '{"scripts": {"a": "' + "npm run a && " * 40 + 'tsc"}}',
        "s.js": "module.exports = ({ github }) => {}\n" + "require('./s.js')\n" * 40,
    }
    assert text_of(needs_of(repository(tmp_path, files), "a").scopes) == "contents: read"


@pytest.mark.parametrize(
    ("js", "files"),
    [
        ("exec.exec('make', ['release'])", {}),
        ("require('./scripts')()", {"scripts/index.js": "require('child_process').execSync('./x')"}),
        ("require('./gone.js')()", {}),
        ("const s = require('./t.js')\ns.b(github)", {
            "t.js": "exports.a = async ({ github }) => 1\nexports.b = async (o) => o.rest.pulls.merge({})"}),
        ("const s = require('./t.js')\ns.go({ github })", {
            "t.js": "exports.no = ({ github }) => 1\nexports.go = async (ctx) => ctx.github.rest.pulls.merge({})"}),
    ],
)  # fmt: skip
def test_github_scripts_that_run_or_load_what_isnt_seen(tmp_path, js, files):
    files = {".github/workflows/ci.yml": workflow(CHECKOUT + script(js)), **HARMLESS, **files}
    assert needs_of(repository(tmp_path, files), "a").unknown


def test_a_required_script_is_followed(tmp_path):
    js = "const f = require('./scripts/f.js')\nawait f({ github, context })"
    files = {
        ".github/workflows/ci.yml": workflow(script(js)),
        "scripts/f.js": "const g = require('./g')\n"
        "module.exports = async ({ github }) => { await github.rest.issues.create({}); await g({ github }) }",
        "scripts/g.js": "module.exports = ({ github }) => github.rest.checks.create({})",
    }
    found = needs_of(repository(tmp_path, files), "a")
    assert not found.unknown and text_of(found.scopes) == "checks: write, issues: write"
    files["scripts/g.js"] = "module.exports = ({ github }) => github.graphql('x')"
    assert needs_of(repository(tmp_path, files), "a").unknown


@pytest.mark.parametrize(
    ("call", "file"),
    [
        ("f({ github })", "module.exports = async ({ github: gh }) => gh.rest.pulls.merge({})"),
        ("f(github)", "module.exports = async (octokit) => octokit.rest.pulls.merge({})"),
        ("f({ octokit: github })", "module.exports = async ({ octokit }) => octokit.rest.pulls.merge({})"),
        ("f({ github })", "module.exports = async (args) => args.github.rest.pulls.merge({})"),
        ("f({ github })", "module.exports = class { constructor({ github }) { this.g = github } }"),
        ("g(github)\nasync function g(o) { await o.rest.pulls.merge({}) }", "module.exports = () => 1"),
    ],
)
def test_github_under_another_name_is_unknown(tmp_path, call, file):
    js = f"const f = require('./s.js')\nawait {call}"
    files = {".github/workflows/ci.yml": workflow(script(js)), "s.js": file}
    assert needs_of(repository(tmp_path, files), "a").unknown


def test_a_required_script_that_pushes(tmp_path):
    js = "require('./s.js')()"
    files = {
        ".github/workflows/ci.yml": workflow(CHECKOUT + script(js)),
        "s.js": "module.exports = () => require('child_process').execSync('git push')",
    }
    assert text_of(needs_of(repository(tmp_path, files), "a").scopes) == "contents: write"


def test_a_local_action_is_followed(tmp_path):
    action = """\
        inputs:
          token: {default: '${{ github.token }}'}
        runs:
          using: composite
          steps:
            - uses: actions/checkout@v7
            - run: gh release create x
              shell: bash
              env: {GH_TOKEN: '${{ inputs.token }}'}
        """
    files = {
        ".github/workflows/ci.yml": workflow("- uses: ./.github/actions/x\n- run: git push\n"),
        ".github/actions/x/action.yml": action,
    }
    found = needs_of(repository(tmp_path, files), "a")
    assert not found.unknown and text_of(found.scopes) == "contents: write"
    other = "- uses: ./.github/actions/x\n  with: {token: '${{ secrets.PAT }}'}\n"
    files[".github/workflows/ci.yml"] = workflow(other)
    assert text_of(needs_of(repository(tmp_path, files), "a").scopes) == "contents: read"


def test_a_called_workflow_needs_what_its_jobs_do(tmp_path):
    ci = "on: push\njobs:\n  a:\n    uses: ./.github/workflows/b.yml\n"
    b = """\
        on: workflow_call
        jobs:
          one: {runs-on: x, permissions: {pages: write}, steps: [{run: x}]}
          two: {runs-on: x, steps: [{uses: softprops/action-gh-release@v3}]}
        """
    files = {".github/workflows/ci.yml": ci, ".github/workflows/b.yml": b}
    found = needs_of(repository(tmp_path, files), "a")
    assert not found.unknown and text_of(found.scopes) == "contents: write, pages: write"
    files[".github/workflows/ci.yml"] = ci.replace(
        "./.github/workflows/b.yml", "o/r/.github/workflows/b.yml@v1"
    )
    assert needs_of(repository(tmp_path, files), "a").unknown


def test_workflows_that_call_each_other_end(tmp_path):
    ci = "on: [push, workflow_call]\njobs:\n  a:\n    uses: ./.github/workflows/ci.yml\n"
    assert needs_of(repository(tmp_path, {".github/workflows/ci.yml": ci}), "a").unknown


def test_the_password_of_a_container():
    job = f"    container: {{image: ghcr.io/o/x, credentials: {{username: x, password: '{SECRET}'}}}}\n"
    assert scopes("- run: x", job=job) == "packages: read"


# --- addresses ---


@pytest.mark.parametrize(
    ("method", "route", "expected"),
    [
        ("GET", "/repos/o/r/issues/comments/5", "issues:read|pull-requests:read"),
        ("GET", "repos/$REPO/issues/$N", "issues:read"),
        ("GET", "https://api.github.com/repos/o/r/releases/latest", "contents:read"),
        ("GET", "/users/x", "-"),
        ("GET", "/repos/o/r/nothing/like/this", None),
        ("GET", "/enterprises/x", None),
        ("GET", "", None),
    ],
)
def test_an_address(method, route, expected):
    assert route_needs(method, route) == expected


# --- what is said ---


def test_the_advice_of_wg002():
    text = workflow("- uses: softprops/action-gh-release@v3") + (
        "  b:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v7\n"
        "  c:\n    runs-on: x\n    steps:\n      - uses: actions/checkout@v7\n"
        "  d:\n    runs-on: x\n    steps:\n      - uses: some/action@v1\n"
        "  e:\n    runs-on: x\n    steps:\n      - run: x\n"
    )
    finding = next(f for f in check(Workflow.parse(text)) if f.rule_id == "WG002")
    assert finding.advice == (
        "From their steps: 'a' needs contents: write (softprops/action-gh-release); 'b', 'c' need contents: read; "
        "'d' can't be worked out (line 18: what some/action needs isn't known); 'e' needs none"
    )
    assert finding.message.endswith("Add e.g. 'permissions: contents: read'")  # what a baseline knows it by
    assert finding.text == f"{finding.message}. {finding.advice}"


def test_the_advice_is_in_every_format(tmp_path, monkeypatch):
    path = tmp_path / ".github/workflows/ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text(workflow("- uses: actions/checkout@v7", top="permissions: write-all\n"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for kind in ("text", "json", "sarif", "github"):
        out = io.StringIO()
        run(["--format", kind], out=out, err=io.StringIO())
        assert "From their steps: 'a' needs contents: read" in out.getvalue(), kind


def test_a_baseline_from_before_the_advice_still_hides_the_finding(tmp_path, monkeypatch):
    path = tmp_path / ".github/workflows/ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text(workflow("- run: x"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    run(["--write-baseline"], out=io.StringIO(), err=io.StringIO())
    path.write_text(workflow("- run: x\n- uses: some/action@" + "a" * 40), encoding="utf-8")
    out = io.StringIO()
    run(["--baseline", ".github/workflow-guard-baseline.json"], out=out, err=io.StringIO())
    assert "WG002" not in out.getvalue()


# --- GraphQL ---

QUERY = "query($o: String!, $n: Int!) { repository(owner: $o, name: $o) { issue(number: $n) { title } } }"


@pytest.mark.parametrize(
    "js",
    [
        f"await github.graphql(`{QUERY}`, {{ o, n }})",
        f"const q = `{QUERY}`\nconst r = await github.graphql(q, {{ o }})",
        f"const q = /* GraphQL */ `{QUERY}`;\nfor (const n of all) await github.graphql(q)",
        f"await github.graphql.paginate(`{QUERY}`)",
        f"const q = `{QUERY}`\nx.q = 1\nif (q == 2 || q >= 3) github.graphql(q)\ngithub.graphql(q)",
        'github.graphql(`{ repository(owner: "${context.repo.owner}", name: "x") { issue(number: ${n}) { id } } }`, {})',
        'github.graphql(\'{ repository(owner: "a", name: "${{ inputs.name }}") { issue(number: 1) { id } } }\')',
    ],
)
def test_the_query_of_a_github_script_is_read(js):
    assert scopes(script(js)) == "issues: read"


@pytest.mark.parametrize(
    "js",
    [
        "github.graphql(query)",
        f"github.graphql(`{QUERY}` + more)",
        f"github.graphql(`{QUERY}`.replace('issue', what))",
        "github.graphql(`{ repository(owner: \"${o}\") { issue(number: 1) { id } } }`.replace('issue', what))",
        f"const q = `{QUERY}` + more\ngithub.graphql(q)",
        f"const q = `{QUERY}`.replace('issue', what)\ngithub.graphql(q)",
        f"let q = `{QUERY}`\nif (x) q = other\ngithub.graphql(q)",
        f"let q = `{QUERY}`\nq += other\ngithub.graphql(q)",
        f"const q = `{QUERY}`\nconst f = (q) => github.graphql(q)",
        f"const q = `{QUERY}`\nconst f = async q => github.graphql(q)",
        f"const q = `{QUERY}`\nfor (const q of all) github.graphql(q)",
        f"x.q = `{QUERY}`\ngithub.graphql(q)",
        f"function a() {{ const q = `{QUERY}` }}\nconst {{ p, q }} = load()\ngithub.graphql(q)",
        f"function a() {{ const q = `{QUERY}` }}\nconst [q] = load()\ngithub.graphql(q)",
        f"function a() {{ const q = `{QUERY}` }}\nconst {{ x: {{ q }} }} = load()\ngithub.graphql(q)",
        f"function a() {{ const q = `{QUERY}` }}\nfor (const {{ q }} of all) github.graphql(q)",
        f"const q = `{QUERY}`\ngithub.graphql(q.x)",
        f"const q = `{QUERY}`\ngithub.graphql(q + more)",
        "const fields = 'id'\ngithub.graphql(`{ repository(owner: 1, name: 2) { ${fields} } }`)",
        "github.graphql({ query })",
        "const run = github.graphql",
        "github.graphql.defaults({})",
    ],
)
def test_a_query_that_isnt_in_sight_is_unknown(js):
    assert "graphql" in unknown(script(js)).lower()


def test_a_mutation_says_what_asks_for_writing():
    js = "github.graphql(`mutation { addDiscussionComment(input: {body: $b}) { comment { id } } }`)"
    found = needs(script(js))
    assert text_of(found.scopes) == "discussions: write"
    assert found.why["discussions"][1] == "GraphQL's addDiscussionComment"


@pytest.mark.parametrize(
    "command",
    [
        f"gh api graphql -f query='{QUERY}' -F o=$OWNER -F n=5 --jq .data",
        f"gh api graphql --paginate --raw-field query='{QUERY}'",
        f"gh api graphql --field=query='{QUERY}' -f o=x",
        f"gh api graphql -fquery='{QUERY}'",
        'gh api graphql -f query="{ repository(owner: \\"$OWNER\\", name: \\"x\\") { issue(number: $N) { id } } }"',
        "gh api graphql -f query='\n      query { # x\n        repository(owner: 1, name: 2) { issue(number: 3) { id } }\n      }'",
        "gh api graphql -f query='{ a_${{ inputs.a }}: repository(owner: 1, name: 2) { issue(number: 3) { id } } }'",
        "ID=$(gh api graphql -f query='{ repository(owner: 1, name: 2) { issue(number: 3) { id } } }' -q .data)",
    ],
)
def test_the_query_of_gh_api_graphql_is_read(command):
    assert scopes(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: |\n    {command}") == "issues: read"


@pytest.mark.parametrize(
    "command",
    [
        "gh api graphql",
        "gh api graphql -f query=@q.graphql",
        "gh api graphql -F query=@-",
        'gh api graphql -f query="$QUERY"',
        'gh api graphql -f query="{ repository(owner: 1, name: 2) { $FIELDS } }"',
        "gh api graphql --input q.json",
        f"gh api graphql --input q.json -f query='{QUERY}'",
        f"gh api graphql -f query='{QUERY}' -f query=\"$OTHER\"",
        f"gh api graphql -f query=\"$OTHER\" -f query='{QUERY}'",
        'curl -H "Authorization: bearer $GH_TOKEN" -d @q.json https://api.github.com/graphql',
    ],
)
def test_a_query_gh_gets_from_elsewhere_is_unknown(command):
    assert "GraphQL" in unknown(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: |\n    {command}")


MINIMIZE = (
    "mutation($i: ID!) { minimizeComment(input: {subjectId: $i, classifier: OUTDATED}) { clientMutationId } }"
)


@pytest.mark.parametrize(
    ("on", "expected"),
    [
        ("push", "issues: write, pull-requests: write"),
        ("issue_comment", "issues: write, pull-requests: write"),
        ("issues", "issues: write"),
        ("pull_request", "pull-requests: write"),
    ],
)
def test_a_comment_is_on_an_issue_or_a_pull_request(on, expected):
    js = f"github.graphql(`{MINIMIZE}`, {{ i: context.payload.comment.node_id }})"
    assert scopes(script(js), on=on) == expected
    gh = f"- env: {{GH_TOKEN: '{TOKEN}', PR: 1}}\n  run: |\n    gh api graphql -f query='{MINIMIZE}' -f i=$PR"
    assert scopes(gh, on=on) == expected


def test_or_on_a_discussion_which_isnt_told_apart():
    js = f"github.graphql(`{MINIMIZE}`, {{ i }})"
    assert "discussion" in unknown(script(js), on="discussion_comment")
    assert "discussion" in unknown(script("const i = await discussionComment()\n" + js))
    gh = f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: |\n    gh api graphql -f query='{MINIMIZE}' -f i=$I"
    assert "discussion" in unknown(gh, on="discussion")
    assert "discussion" in unknown("- id: discussion\n  run: echo\n" + gh)


def test_gh_pr_ready_needs_to_write_contents():
    for command in ("gh pr ready 1", "gh pr ready 1 --undo"):
        found = scopes(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: {command}")
        assert found == "contents: write, pull-requests: write"


ALL_CHECKS = "actions: read, checks: read, contents: read, pull-requests: read, statuses: read"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("gh pr view 1", ALL_CHECKS),
        ("gh pr checks 1 --watch", ALL_CHECKS),
        ("gh pr view 1 --json title,statusCheckRollup", ALL_CHECKS),
        ("gh pr view 1 --json title,somethingNew", ALL_CHECKS),
        ('gh pr view 1 --json "$FIELDS"', ALL_CHECKS),
        ("gh pr view 1 --json", ALL_CHECKS),
        ("gh pr checks 1 --json name,state", ALL_CHECKS),
        ("gh pr view 1 --json title,body,commits --jq .title", "contents: read, pull-requests: read"),
        ("gh pr view 1 --json title --json somethingNew", ALL_CHECKS),
        ('gh pr view --json title "$PR"', "contents: read, pull-requests: read"),
        ("gh pr view 1 --json=headRefName", "contents: read, pull-requests: read"),
        ("gh pr view 1 --json 'title, files'", "contents: read, pull-requests: read"),
        (
            "gh pr view 1 --json closingIssuesReferences",
            "contents: read, issues: read, pull-requests: read",
        ),
    ],
)
def test_what_gh_reads_of_a_pull_request(command, expected):
    """As measured: docs/graphql-permissions.md."""
    assert scopes(f"- env: {{GH_TOKEN: '{TOKEN}'}}\n  run: {command}") == expected
