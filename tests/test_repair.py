"""--fix for WG004, WG008 and WG006: the edits in the file, and what is left alone."""

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

import workflow_guard
from workflow_guard.cli import run
from workflow_guard.repair import repair
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import differential_fix  # noqa: E402

TITLE = "${{ github.event.issue.title }}"
HEAD = "on: issues\npermissions: {}\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"


def fix(text, ignore=frozenset()):
    return repair(text, Workflow.parse(text, exact_marks=True), ignore)


def fixed(steps, head=HEAD):
    """The steps after the fix; every finding has to be fixed."""
    result = fix(head + steps)
    assert not result.kept, result.kept
    assert result.text.startswith(head)
    left = {f.rule_id for f in check(Workflow.parse(result.text))}
    assert not left & {"WG004", "WG006", "WG008"}
    return result.text[len(head) :]


def kept(steps, head=HEAD):
    """Why the only finding stays; the file must not change."""
    result = fix(head + steps)
    assert result.text == head + steps and not result.fixed
    assert len(result.kept) == 1, result.kept
    return result.kept[0].text.split(": ", 1)[1]


# --- WG004 and WG008 ---


def test_a_pasted_value_moves_to_env():
    assert fixed(f'      - run: echo "{TITLE}"\n') == (
        f'      - env:\n          ISSUE_TITLE: {TITLE}\n        run: echo "$ISSUE_TITLE"\n'
    )


def test_a_named_step_with_a_block_and_two_findings():
    steps = (
        "      - name: x  # why\n"
        "        run: |\n"
        "          # it's\n"
        f"          echo '{TITLE}' {TITLE}\n"
        '          curl -H "Authorization: ${{ secrets.GH_TOKEN }}" u\n'
        "        shell: bash\n"
    )
    assert fixed(steps) == (
        "      - name: x  # why\n"
        "        env:\n"
        f"          ISSUE_TITLE: {TITLE}\n"
        "          SECRET_GH_TOKEN: ${{ secrets.GH_TOKEN }}\n"
        "        run: |\n"
        "          # it's\n"
        '          echo "$ISSUE_TITLE" "$ISSUE_TITLE"\n'
        '          curl -H "Authorization: $SECRET_GH_TOKEN" u\n'
        "        shell: bash\n"
    )


def test_an_existing_env_gets_the_name_first_and_keeps_its_comments():
    steps = f"      - run: echo {TITLE}\n        env:\n            # the rest\n            A: b  # c\n"
    assert fixed(steps) == (
        '      - run: echo "$ISSUE_TITLE"\n'
        "        env:\n"
        "            # the rest\n"
        f"            ISSUE_TITLE: {TITLE}\n"
        "            A: b  # c\n"
    )


def test_an_env_in_braces():
    assert fixed(f"      - run: echo {TITLE}\n        env: {{A: b}}\n") == (
        f"      - run: echo \"$ISSUE_TITLE\"\n        env: {{ISSUE_TITLE: '{TITLE}', A: b}}\n"
    )


def test_a_variable_that_is_there_already_is_used():
    steps = f"      - run: echo {TITLE}\n        env:\n          T: {TITLE}\n"
    assert fixed(steps) == steps.replace(f"echo {TITLE}", 'echo "$T"')
    # ... unless the script gives it another value.
    steps = steps.replace("run: echo", "run: T=1; echo")
    assert "ISSUE_TITLE: ${{" in fixed(steps)


def test_a_name_that_is_taken_gets_a_number():
    head = HEAD.replace("permissions", "env: {ISSUE_TITLE: x}\npermissions")
    steps = f"      - run: ISSUE_TITLE_2=1; echo {TITLE}\n"
    assert f"ISSUE_TITLE_3: {TITLE}\n" in fixed(steps, head)


def test_a_value_from_env_is_read_where_it_is():
    head = HEAD.replace("    steps:", f"    env:\n      Title: {TITLE}\n    steps:")
    assert fixed('      - run: echo "${{ env.title }}"\n', head) == '      - run: echo "$Title"\n'
    assert kept('      - run: Title=x; echo "${{ env.title }}"\n', head) == "the script changes $Title"


def test_expressions_that_need_quotes_in_yaml():
    expr = "${{ format('a: {0} #', github.event.issue.title) }}"
    text = fixed(f"      - run: |\n          echo {expr}\n")
    assert "ISSUE_TITLE: '${{ format(''a: {0} #'', github.event.issue.title) }}'\n" in text


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (f"run: 'echo {TITLE}'", "run: 'echo \"$ISSUE_TITLE\"'"),
        (f"run: 'echo {TITLE} x\"y\"'", 'run: \'echo "$ISSUE_TITLE" x"y"\''),
        (f'run: "echo {TITLE}"', 'run: "echo \\"$ISSUE_TITLE\\""'),
        (
            f"run: >-\n          echo {TITLE}\n          b",
            'run: >-\n          echo "$ISSUE_TITLE"\n          b',
        ),
        (f"run: echo {TITLE}\n          b", 'run: echo "$ISSUE_TITLE"\n          b'),
    ],
)
def test_every_yaml_style(before, after):
    assert fixed(f"      - {before}\n") == (
        f"      - env:\n          ISSUE_TITLE: {TITLE}\n        {after}\n"
    )


def test_windows_line_endings_stay():
    text = (HEAD + f"      - run: |\n          echo {TITLE}\n      - uses: actions/checkout@v4\n").replace(
        "\n", "\r\n"
    )
    result = fix(text)
    assert not result.kept
    assert "\n" not in result.text.replace("\r\n", "")
    assert result.text.endswith("checkout@v4\r\n        with:\r\n          persist-credentials: false\r\n")


def test_a_github_script():
    steps = (
        "      - uses: actions/github-script@v7\n"
        "        with:\n"
        "          script: |\n"
        f"            const t = '{TITLE}', l = ${{{{ toJSON(github.event.pull_request.head) }}}}\n"
    )
    assert fixed(steps) == (
        "      - uses: actions/github-script@v7\n"
        "        env:\n"
        f"          ISSUE_TITLE: {TITLE}\n"
        "          PULL_REQUEST_HEAD_JSON: ${{ toJSON(github.event.pull_request.head) }}\n"
        "        with:\n"
        "          script: |\n"
        "            const t = process.env.ISSUE_TITLE, l = JSON.parse(process.env.PULL_REQUEST_HEAD_JSON)\n"
    )


@pytest.mark.parametrize(
    ("steps", "why"),
    [
        (f"      - run: ssh h {TITLE}\n", "'ssh' runs it as code"),
        (f"      - run: echo '{TITLE}\n", "the quotes in the script don't add up"),
        (f"      - {{run: 'echo {TITLE}'}}\n", "the step is written in {...}"),
        (f'      - run: "echo\\t{TITLE}"\n', "the script is written with YAML escapes"),
        (
            f"      - run: echo {TITLE}\n        shell: pwsh\n",
            "only bash and sh scripts are fixed, this one is for 'pwsh'",
        ),
        (
            f"      - run: echo {TITLE}\n        env: ${{{{ fromJSON('[]') }}}}\n",
            "the step's 'env:' isn't a list of names",
        ),
        (
            "      - uses: actions/github-script@v7\n        with:\n          script: |\n"
            "            const e = ${{ toJSON(github.event) }}\n",
            "all of it may be too long for a variable; pass the fields the script needs",
        ),
        (
            f"      - uses: appleboy/ssh-action@v1\n        with:\n          script: echo {TITLE}\n",
            "a variable has to reach the script of appleboy/ssh-action in its own way",
        ),
        (
            "      - run: echo '${{ env.X || github.event.issue.title }}'\n",
            "in 'env:' it could not see the step's own variables",
        ),
    ],
)
def test_what_stays_in_the_script(steps, why):
    assert kept(steps) == why


def test_part_of_a_script_can_be_fixed():
    result = fix(HEAD + f"      - run: |\n          echo {TITLE}\n          eval {TITLE}\n")
    assert f'echo "$ISSUE_TITLE"\n          eval {TITLE}\n' in result.text
    assert [(n.line, n.rule_id) for n in result.fixed] == [(8, "WG004")]
    assert [(n.line, n.rule_id) for n in result.kept] == [(9, "WG004")]


@pytest.mark.parametrize(
    ("runner", "bash"),
    [
        ("ubuntu-24.04", True),
        ("[self-hosted, linux]", True),
        ("{group: g, labels: ubuntu-8}", True),
        ("${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-latest, macos-15]}}", True),
        ("my-runner\n    container: node", True),
        ("my-runner\n    defaults: {run: {shell: bash}}", True),
        ("windows-latest", False),
        ("self-hosted", False),
        ("${{ inputs.runner }}", False),
        ("${{ inputs.os || 'ubuntu-latest' }}", False),
        (
            "${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-latest], include: '${{ fromJSON(1) }}'}}",
            False,
        ),
        ("${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-latest, windows-latest]}}", False),
        (
            "${{ matrix.os }}\n    strategy: {matrix: {os: [ubuntu-latest], include: [{os: windows-11}]}}",
            False,
        ),
    ],
)
def test_scripts_are_only_fixed_where_the_shell_is_known(runner, bash):
    result = fix(HEAD.replace("ubuntu-latest", runner) + f"      - run: echo {TITLE}\n")
    assert bool(result.fixed) == bash and bool(result.kept) != bash


def test_a_composite_action():
    head = "name: x\ninputs:\n  path: {default: a}\n  dir: {default: '~/x'}\n"
    head += "runs:\n  using: composite\n  steps:\n"
    text = head + (
        "    - run: cd ${{ inputs.path }} && npm test ${{ inputs.path }}\n      shell: bash\n"
        "    - run: cd ${{ inputs.dir }}\n      shell: bash\n"
    )
    result = fix(text)
    assert result.text == head + (
        "    - env:\n        IN_PATH: ${{ inputs.path }}\n"
        '      run: cd "$IN_PATH" && npm test ${{ inputs.path }}\n      shell: bash\n'
        "    - run: cd ${{ inputs.dir }}\n      shell: bash\n"
    )
    assert [n.text.split(": ", 1)[1] for n in result.kept] == [
        "without quotes it may be several arguments, or none",
        "the input's default is written for the shell",
    ]


def test_ignored_rules_and_lines_are_left_alone():
    steps = f"      - run: echo {TITLE}  # workflow-guard: ignore[WG004]\n      - uses: actions/checkout@v4\n"
    result = fix(HEAD + steps, frozenset({"WG006"}))
    assert (result.text, result.fixed, result.kept) == (HEAD + steps, [], [])


def test_steps_shared_through_an_alias():
    steps = f"      - &s\n        run: echo {TITLE}\n      - *s\n"
    result = fix(HEAD + steps)
    assert result.text.count("ISSUE_TITLE: ") == 1 and len(result.fixed) >= 1
    env = (
        f"      - run: echo a\n        env: &e\n          A: b\n      - run: echo {TITLE}\n        env: *e\n"
    )
    assert kept(env) == "it is shared with another step (a YAML alias)"


def test_a_script_shared_through_an_alias_is_not_changed_for_one_of_its_steps():
    text = HEAD + f"      - run: &s |\n          echo {TITLE}\n      - run: *s\n"
    result = fix(text)
    assert result.text == text and {n.text.split(": ", 1)[1] for n in result.kept} == {
        "it is shared with another step (a YAML alias)"
    }


def test_a_name_a_shell_cannot_read_is_not_used():
    steps = f"      - run: echo {TITLE}\n        env:\n          MY-TITLE: {TITLE}\n"
    assert 'echo "$ISSUE_TITLE"' in fixed(steps)


def test_a_name_an_earlier_step_sets_is_not_hidden():
    steps = f"      - run: echo ISSUE_TITLE=a >> $GITHUB_ENV\n      - run: echo {TITLE} $ISSUE_TITLE\n"
    assert 'echo "$ISSUE_TITLE_2" $ISSUE_TITLE' in fixed(steps)


@pytest.mark.parametrize(
    "command",
    [
        "docker build ${{ github.head_ref && format('--tag {0} --push', github.head_ref) || '' }} .",
        "mvn deploy -P ${{ secrets.MVN_ARGS }}",
        "git diff --name-only ${{ github.head_ref }}",
    ],
)
def test_what_may_be_several_arguments_or_none(command):
    assert kept(f"      - run: {command}\n") == "without quotes it may be several arguments, or none"


def test_an_input_that_may_be_a_pattern_for_files():
    head = (
        "on:\n  workflow_call:\n    inputs:\n      what: {default: '*.txt', type: string}\n"
        "permissions: {}\njobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
    )
    assert kept("      - run: ls dist/${{ inputs.what }}\n", head) == (
        "without quotes it may be a pattern for file names"
    )
    assert "$IN_WHAT" in fixed('      - run: ls "dist/${{ inputs.what }}"\n', head)


# --- WG006 ---

CHECKOUT = "      - uses: actions/checkout@v4  # x\n"


def test_a_checkout_without_inputs():
    assert fixed(CHECKOUT + "      - run: make\n") == (
        CHECKOUT + "        with:\n          persist-credentials: false\n      - run: make\n"
    )
    assert fixed(CHECKOUT.rstrip("\n")) == CHECKOUT + "        with:\n          persist-credentials: false"


def test_git_on_this_machine_only():
    script = "sudo apt-get install -y git curl; git log -1; git -C x diff | cat; ls .git/hooks"
    assert "persist-credentials: false" in fixed(CHECKOUT + f"      - run: {script}\n")


def test_a_checkout_with_inputs():
    assert fixed("      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n") == (
        "      - uses: actions/checkout@v4\n        with:\n"
        "          persist-credentials: false\n          fetch-depth: 0\n"
    )
    assert "with: {persist-credentials: false, ref: x}" in fixed(
        "      - uses: actions/checkout@v4\n        with: {ref: x}\n"
    )


@pytest.mark.parametrize(
    ("steps", "why"),
    [
        (
            CHECKOUT + "      - run: |\n          make\n          git  -C x push\n",
            "a step runs 'git -C x push'",
        ),
        (CHECKOUT + "      - run: git fetch origin main\n", "a step runs 'git fetch origin main'"),
        (CHECKOUT + "      - run: gh pr checkout 1\n", "a step runs 'gh pr checkout'"),
        (
            CHECKOUT + f"      - uses: peter-evans/create-pull-request@{'a' * 40}\n",
            "peter-evans/create-pull-request may need it",
        ),
        (
            CHECKOUT + "      - run: |\n          git \\\n            fetch origin\n",
            "a step runs 'git fetch origin'",
        ),
        (CHECKOUT + "      - run: git -c 'a=b c' fetch\n", "a step runs 'git -c 'a=b c' fetch'"),
        (CHECKOUT + "      - run: git remote show origin\n", "a step runs 'git remote show origin'"),
        (CHECKOUT + "      - run: /usr/bin/git fetch\n", "a step runs 'git fetch'"),
        (CHECKOUT + "      - run: 'echo \"see #1\"; git fetch'\n", "a step runs 'git fetch'"),
        (CHECKOUT + '      - run: |\n          echo "see #1"; git fetch\n', "a step runs 'git fetch'"),
        (CHECKOUT + "      - run: $(which git) fetch\n", "a step runs '$(... git) ...'"),
        (CHECKOUT + "      - run: echo fetch origin | xargs git\n", "a step runs 'git'"),
        (CHECKOUT + "      - run: |\n          G='git -C sub'; $G fetch\n", "a step runs 'git -C sub''"),
        (CHECKOUT + "      - run: npx semantic-release\n", "a step runs 'semantic-release'"),
        (
            CHECKOUT + "      - uses: ./.github/actions/x\n",
            "what ./.github/actions/x does with git isn't checked",
        ),
        ("      - uses: actions/checkout@v4\n        with: {token: x}\n", "'token:' may need it"),
        (
            "      - uses: actions/checkout@v4\n        with: {submodules: true}\n",
            "'submodules:' may need it",
        ),
        (
            "      - uses: actions/checkout@v4\n        with: {persist-credentials: true}\n",
            "the step asks for it",
        ),
        ("      - {uses: actions/checkout@v4}\n", "the step is written in {...}"),
    ],
)
def test_a_checkout_whose_token_may_be_needed(steps, why):
    assert kept(steps) == why


@pytest.mark.parametrize(
    ("permissions", "safe"),
    [
        ("permissions: read-all", True),
        ("permissions: {contents: read}", True),
        ("permissions: {issues: write}", True),
        ("permissions: {contents: write}", False),
        ("permissions: write-all", False),
        ("x: y", False),
    ],
)
def test_the_jobs_permissions_decide(permissions, safe):
    result = fix(HEAD.replace("permissions: {}", permissions) + CHECKOUT)
    assert bool(result.fixed) == safe and bool(result.kept) != safe


# --- the command line ---


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    return run(["--no-config", *map(str, argv)], out, err), out.getvalue(), err.getvalue()


def test_fix_writes_the_file_and_reports_what_is_left(tmp_path):
    file = tmp_path / "a.yml"
    file.write_text(
        HEAD + f"      - run: |\n          echo {TITLE}\n          eval {TITLE}\n", encoding="utf-8"
    )
    code, out, err = cli("--fix", "--ignore", "WG001", file)
    assert code == 1 and out.count("WG004") == 1 and ":11:" in out
    assert "a.yml:8: WG004 fixed: ${{ github.event.issue.title }} moved to env: ISSUE_TITLE\n" in err
    assert (
        "a.yml:9: WG004 not fixed: ${{ github.event.issue.title }} stays in the script: 'eval' runs it" in err
    )
    before = file.read_bytes()
    assert "fixed: ${{ github.event.issue.title }} moved" not in cli("--fix", "--ignore", "WG001", file)[2]
    assert file.read_bytes() == before


def test_diff_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    text = HEAD + f"      - run: echo {TITLE}\n"
    Path("a.yml").write_text(text, encoding="utf-8", newline="")
    code, out, _ = cli("--diff", "--ignore", "WG001", "a.yml")
    assert code == 1 and Path("a.yml").read_text(encoding="utf-8") == text
    assert out.startswith("--- a/a.yml\n+++ b/a.yml\n@@ ")
    assert f"-      - run: echo {TITLE}\n+      - env:\n" in out
    assert cli("--diff", "--ignore", "WG001,WG004", "a.yml")[:2] == (0, "")
    Path("b.yml").write_text("a: [", encoding="utf-8")
    code, _, err = cli("--diff", "--ignore", "WG001", "a.yml", "b.yml")
    assert code == 2 and "b.yml: error: not valid YAML" in err


@pytest.mark.parametrize("ending", ["\n", "\r\n"])
@pytest.mark.parametrize("last", ["\n", ""])
def test_git_applies_the_diff(tmp_path, ending, last):
    step = f"      - run: |\n          cat <<-EOF\n          \tžluť 🎉 {TITLE}\n          \tEOF\n"
    step += "      - uses: actions/checkout@v4"
    before = (HEAD + step + last).replace("\n", ending).encode()
    (tmp_path / "a.yml").write_bytes(before)
    env = {**os.environ, "PYTHONPATH": str(Path(workflow_guard.__file__).parents[1])}
    argv = [sys.executable, "-m", "workflow_guard", "--no-config", "--ignore", "WG001", "a.yml"]

    def call(option):
        return subprocess.run([*argv, option], cwd=tmp_path, env=env, capture_output=True)

    patch = call("--diff")
    assert patch.returncode == 1 and (tmp_path / "a.yml").read_bytes() == before
    git = ["git", "-c", "core.autocrlf=false", "-c", "core.whitespace=cr-at-eol", "apply", "-"]
    subprocess.run(git, cwd=tmp_path, input=patch.stdout, check=True)
    applied = (tmp_path / "a.yml").read_bytes()
    (tmp_path / "a.yml").write_bytes(before)
    call("--fix")
    assert (tmp_path / "a.yml").read_bytes() == applied != before


def test_ignore_can_be_repeated(tmp_path):
    file = tmp_path / "a.yml"
    steps = f"      - run: echo {TITLE}\n      - uses: actions/checkout@v4\n"
    file.write_text(HEAD + steps, encoding="utf-8")
    code, out, _ = cli("--ignore", "WG001", "--ignore", "WG004", "--ignore", "WG006", file)
    assert (code, out) == (0, "")


def test_callers_in_other_files_are_known_to_the_fix(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    flows = tmp_path / ".github" / "workflows"
    flows.mkdir(parents=True)
    called = (
        "on:\n  workflow_call:\n    inputs: {title: {type: string}}\npermissions: {}\n"
        "jobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo ${{ inputs.title }}\n"
    )
    (flows / "called.yml").write_text(called, encoding="utf-8")
    caller = "on: push\npermissions: {}\njobs:\n  a:\n    uses: ./.github/workflows/called.yml\n"
    caller += "    with: {title: fine}\n"
    (flows / "caller.yml").write_text(caller, encoding="utf-8")
    assert cli("--fix", "--ignore", "WG001")[0] == 0  # the only caller passes a fixed text
    assert (flows / "called.yml").read_text(encoding="utf-8") == called


def test_the_example_in_the_readme():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    block = readme.split("### Repairing findings")[1].split("```diff\n")[1].split("```")[0].splitlines()
    before = "".join(line[1:] + "\n" for line in block if line[0] != "+")
    after = "".join(line[1:] + "\n" for line in block if line[0] != "-")
    assert fixed(before) == after


# --- against bash and Node ---


@pytest.mark.skipif(differential_fix.bash() is None, reason="no bash")
def test_random_bash_does_the_same_after_the_fix():
    report = differential_fix.compare("bash", seed=1, count=60)
    assert not report.differences, "\n\n".join(report.differences[:3])
    assert report.compared > 40 and report.attacked > 30, report.text()


@pytest.mark.skipif(differential_fix.shutil.which("node") is None, reason="no Node")
def test_random_javascript_does_the_same_after_the_fix():
    report = differential_fix.compare("javascript", seed=1, count=2000)
    assert not report.differences, "\n\n".join(report.differences[:3])
    assert report.compared > 1800 and report.attacked > 1500, report.text()
