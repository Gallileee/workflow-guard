"""WG011: releases built from a cache, and outsiders' runs that may write one."""

import textwrap
import time

import pytest

from workflow_guard.calls import link_local_calls
from workflow_guard.model import Severity
from workflow_guard.rules import check
from workflow_guard.workflow import Workflow

SHA = "a" * 40
CACHE = f"- uses: actions/cache@{SHA}"
PUBLISH = "- run: npm publish"


def wg011(text: str):
    found = check(Workflow.parse(textwrap.dedent(text), "wf.yml"))
    return [(f.line, f.severity, f.message) for f in found if f.rule_id == "WG011"]


def job(*steps: str, on: str = "push", extra: str = "", top: str = "") -> str:
    body = "\n".join(f"      {line}" for step in steps for line in step.splitlines())
    lines = "".join(f"    {line}\n" for line in extra.splitlines())
    return f"on: {on}\n{top}\njobs:\n  a:\n    runs-on: x\n{lines}    steps:\n{body}\n"


def step(uses: str, *inputs: str, cond: str = "") -> str:
    text = f"- uses: {uses}"
    if cond:
        text += f"\n  if: {cond}"
    return text + ("\n  with:\n" + "\n".join(f"    {line}" for line in inputs) if inputs else "")


# --- a cache in the job that publishes -----------------------------------------------------------


def test_a_cache_before_npm_publish():
    ((line, severity, message),) = wg011(job(CACHE, PUBLISH))
    assert (line, severity) == (7, Severity.LOW)
    assert "actions/cache restores a cache" in message and "'npm publish'" in message


@pytest.mark.parametrize(
    "cached",
    [
        step("actions/cache/restore@v4", "path: x"),
        step("Swatinem/rust-cache@v2"),
        step("actions/setup-go@v6"),
        step("actions/setup-go@v3", "cache: true"),
        step("actions/setup-node@v6", "cache: npm"),
        step("actions/setup-python@v6", "cache: pip"),
        step("ruby/setup-ruby@v1", "bundler-cache: true"),
        step("astral-sh/setup-uv@v7", "enable-cache: true"),
        step("gradle/actions/setup-gradle@v5"),
        step("jdx/mise-action@v3"),
        step("actions/setup-node@v6", "cache: ${{ github.event_name == 'push' && 'npm' || '' }}"),
    ],
)
def test_steps_that_restore_a_cache(cached):
    assert len(wg011(job(cached, PUBLISH))) == 1


@pytest.mark.parametrize(
    "clean",
    [
        step("actions/cache/save@v4", "path: x"),
        step("actions/cache@v4", "lookup-only: true"),
        step("actions/setup-go@v6", "cache: false"),
        step("actions/setup-go@v3"),
        step(f"actions/setup-go@{SHA}  # v3.5.0"),
        step("actions/setup-node@v6"),
        step("actions/setup-node@v6", "cache: ''"),
        step("actions/setup-node@v6", "cache: ${{ matrix.cache }}"),
        step("actions/setup-node@v6", "cache: ${{ github.event_name == 'pull_request' && 'npm' || '' }}"),
        step("actions/setup-go@v6", "cache: ${{ !startsWith(github.ref, 'refs/') }}"),
        step("astral-sh/setup-uv@v7"),  # 'auto' leaves the cache out of releases
        step("gradle/actions/setup-gradle@v5", "cache-disabled: true"),
        step("actions/cache@v4", cond="github.event_name == 'pull_request'"),
        step("actions/cache@v4", cond="${{ github.event_name != 'push' }}"),
    ],
)
def test_steps_that_do_not(clean):
    assert wg011(job(clean, PUBLISH)) == []


@pytest.mark.parametrize(
    "command",
    [
        "npm publish --access public",
        "pnpm --filter x publish",
        "pnpm --filter=x -r publish --no-git-checks",
        "yarn workspace x npm publish",
        "cargo +stable publish",
        "cargo publish -p x",
        "./mvnw -B -DskipTests clean deploy",
        "mvn deploy",
        "./gradlew build :lib:publish",
        "gradle publishPlugins",
        "docker build --push .",
        "docker buildx bake --push",
        'gh release create "$TAG" --title "Release $TAG" dist/*',
        'gh release create v1 a.zip --notes "first line',
        "gh release create v1 --generate-notes && npm publish",
        'gh release create "$TAG" -F notes.md "${files[@]}"',
        "pnpm -r publish",
        "NODE_AUTH_TOKEN=x npm publish",
        "cd pkg && npm publish",
        "if true; then cargo publish; fi",
        "python -m twine upload dist/*",
        "uv publish",
        "npx semantic-release",
        "npx --yes semantic-release",
        'gh release upload "$TAG" dist/*',
        "docker push ghcr.io/x/y",
        "docker buildx build -t x --push .",
        "goreleaser release --clean",
    ],
)
def test_commands_that_publish(command):
    assert len(wg011(job(CACHE, f"- run: |\n    set -e\n    {command}"))) == 1


@pytest.mark.parametrize(
    "command",
    [
        'echo "run npm publish by hand"',
        "# npm publish",
        "npm publish --dry-run",
        "goreleaser release --snapshot",
        "gh release view v1",
        "docker buildx build -t x .",
        "npm run publish-docs",
        "pnpm --filter x run publish",
        "mvn verify",
        "mvn verify && ./deploy",
        "./gradlew publishToMavenLocal",
        "./gradlew publishAllPublicationsToMavenLocal",
        "docker buildx bake",
        'gh release create "$TAG" --generate-notes',
        "gh release create v1 --title 'A b' --notes-file notes.md && echo done",
        'gh release create v1 --notes "first line',
        "npm test",
    ],
)
def test_commands_that_do_not(command):
    assert wg011(job(CACHE, f"- run: |\n    {command}")) == []


@pytest.mark.parametrize(
    "action",
    [
        step("pypa/gh-action-pypi-publish@release/v1"),
        step("softprops/action-gh-release@v2", "files: dist/*"),
        step("ncipollo/release-action@v1", "artifacts: dist/*"),
        step("docker/bake-action@v6", "push: true"),
        step("docker/bake-action@v6", "set: '*.output=type=registry'"),
        step("goreleaser/goreleaser-action@v6", "args: release --clean"),
        step("docker/build-push-action@v6", "push: true"),
        step("docker/build-push-action@v6", "push: ${{ github.event_name != 'pull_request' }}"),
        step("docker/build-push-action@v6", "outputs: type=image,push=true"),
        step("changesets/action@v1", "publish: npm run release"),
    ],
)
def test_actions_that_publish(action):
    assert len(wg011(job(CACHE, action))) == 1


@pytest.mark.parametrize(
    "action",
    [
        step("goreleaser/goreleaser-action@v6", "args: release --snapshot"),
        step("goreleaser/goreleaser-action@v6", "args: build"),
        step("docker/build-push-action@v6"),
        step("docker/bake-action@v6"),
        step("softprops/action-gh-release@v2"),  # only notes: nothing built here is released
        step("ncipollo/release-action@v1", "body: x"),
        step("docker/build-push-action@v6", "push: ${{ github.event_name == 'pull_request' }}"),
        step("changesets/action@v1"),
    ],
)
def test_actions_that_do_not(action):
    assert wg011(job(CACHE, action)) == []


def test_many_variables_before_a_command_are_read_quickly():
    line = 'A="x" ' * 2000
    assert wg011(job(CACHE, f"- run: |\n    {line}npm test")) == []
    assert len(wg011(job(CACHE, f"- run: |\n    {line}npm publish"))) == 1


@pytest.mark.parametrize(
    "word",
    [
        "mvn ",
        "npm -a ",
        "yarn a ",
        ":a:",
        "gradle :a:",
        "docker build ",
        "docker build --cache-from ",
        "a=b ",
    ],
)
def test_long_lines_are_read_quickly(word):
    start = time.perf_counter()
    wg011(job(CACHE, "- run: |\n    gradle " + word * (40_000 // len(word))))
    assert time.perf_counter() - start < 5


def test_an_image_built_from_the_actions_cache():
    image = step(
        "docker/build-push-action@v6",
        "push: true",
        "cache-from: |",
        "  type=registry,ref=x",
        "  type=gha,scope=${{ steps.x.outputs.y }}",
    )
    ((_, _, message),) = wg011(job(image))
    assert "publishes an image built from a cache" in message
    assert (
        wg011(job(step("docker/build-push-action@v6", "push: true", "cache-from: type=registry,ref=x"))) == []
    )


@pytest.mark.parametrize(
    "line",
    [
        "docker buildx build --cache-from type=gha --push .",
        "docker buildx build --push --cache-from=type=gha,scope=x .",
        "docker buildx build --push . --cache-from type=registry,ref=x --cache-from type=gha",
    ],
)
def test_an_image_built_by_a_command_from_the_actions_cache(line):
    ((_, _, message),) = wg011(job(f"- run: {line}"))
    assert "publishes an image built from a cache" in message
    assert wg011(job("- run: docker buildx build --push --cache-from type=registry,ref=x .")) == []


def test_a_bake_from_the_actions_cache():
    bake = step("docker/bake-action@v6", "push: true", "set: '*.cache-from=type=gha'")
    assert len(wg011(job(bake))) == 1


def test_setup_go_caches_only_with_a_go_mod_at_the_root(tmp_path):
    flow = tmp_path / ".github" / "workflows" / "ci.yml"
    flow.parent.mkdir(parents=True)

    def lines(text):
        flow.write_text(text)
        return [f.line for f in check(Workflow.load(flow, str(flow))) if f.rule_id == "WG011"]

    plain = job(step("actions/setup-go@v6", "go-version-file: cmd/go.mod"), PUBLISH)
    assert lines(plain) == [7]  # only the workflows are here: nothing is known about go.mod
    (tmp_path / ".git").mkdir()
    assert lines(plain) == []
    path = job(step("actions/setup-go@v6", "cache-dependency-path: cmd/go.sum"), PUBLISH)
    assert lines(path) == [7]
    (tmp_path / "go.mod").write_text("module x\n")
    assert lines(plain) == [7]


def test_a_cache_after_the_last_publish_is_fine():
    assert wg011(job(PUBLISH, CACHE)) == []


# --- which runs count ----------------------------------------------------------------------------


@pytest.mark.parametrize("on", ["pull_request", "merge_group"])
def test_a_workflow_that_never_releases(on):
    assert wg011(job(CACHE, PUBLISH, on=on)) == []


@pytest.mark.parametrize("on", ["release", "workflow_dispatch", "schedule", "workflow_call", "workflow_run"])
def test_other_triggers(on):
    assert len(wg011(job(CACHE, PUBLISH, on=on))) == 1


def test_a_cache_only_outside_the_release_run():
    cached = step("actions/cache@v4", cond="${{ !startsWith(github.ref, 'refs/tags/') }}")
    tagged = "- run: npm publish\n  if: startsWith(github.ref, 'refs/tags/')"
    assert wg011(job(cached, tagged)) == []
    assert wg011(job(cached, PUBLISH, on="{push: {tags: ['v*']}}")) == []
    assert len(wg011(job(cached, PUBLISH, on="{push: {branches: [main]}}"))) == 1


def test_conditions_and_inputs_that_are_not_known_may_publish():
    maybe = "- run: npm publish\n  if: inputs.release"
    assert len(wg011(job(CACHE, maybe, on="workflow_dispatch"))) == 1
    image = step("docker/build-push-action@v6", "push: ${{ inputs.push }}")
    assert len(wg011(job(CACHE, image, on="workflow_dispatch"))) == 1


def test_tags_and_branches_in_one_push_trigger():
    tagged = "- run: npm publish\n  if: startsWith(github.ref, 'refs/tags/')"
    assert len(wg011(job(CACHE, tagged, on="{push: {branches: [main], tags: ['v*']}}"))) == 1
    assert wg011(job(CACHE, tagged, on="{push: {branches: [main]}}")) == []


def test_a_publish_on_a_branch_with_another_name():
    on = "{push: {branches: [trunk]}}"
    publish = "- run: npm publish\n  if: github.ref == 'refs/heads/trunk'"
    assert len(wg011(job(CACHE, publish, on=on))) == 1


@pytest.mark.parametrize("mode", ["none", "write-only"])
def test_cache_mode_turns_it_off(mode):
    assert wg011(job(CACHE, PUBLISH, extra=f"cache-mode: {mode}")) == []
    assert wg011(job(CACHE, PUBLISH, top=f"cache-mode: {mode}")) == []


def test_the_jobs_cache_mode_wins():
    assert len(wg011(job(CACHE, PUBLISH, top="cache-mode: none", extra="cache-mode: read"))) == 1


def test_an_ignore_comment():
    assert wg011(job(f"{CACHE}  # workflow-guard: ignore[WG011]", PUBLISH)) == []


# --- artifacts from another job -------------------------------------------------------------------

TWO_JOBS = """\
on: push
jobs:
  build:
    steps:
      - uses: actions/cache@v4
      - uses: actions/upload-artifact@v4
        with: {{name: {up}}}
  release:
    needs: {needs}
    steps:
      - uses: actions/download-artifact@v4
        with: {{{down}}}
      - uses: softprops/action-gh-release@v2
        with: {{files: dist/*}}
"""


@pytest.mark.parametrize("down", ["name: dist", "", "pattern: d*", "name: '${{ env.X }}'"])
def test_a_job_whose_artifacts_are_published(down):
    ((line, _, message),) = wg011(TWO_JOBS.format(up="dist", needs="build", down=down))
    assert line == 5
    assert "job 'release' publishes this job's artifacts" in message


def test_other_artifacts_or_no_needs():
    assert wg011(TWO_JOBS.format(up="coverage", needs="build", down="name: dist")) == []
    assert wg011(TWO_JOBS.format(up="coverage", needs="build", down="pattern: dist-*")) == []
    assert wg011(TWO_JOBS.format(up="dist", needs="[]", down="name: dist")) == []


def test_a_local_action_that_restores_a_cache(tmp_path):
    action = tmp_path / ".github" / "actions" / "setup" / "action.yml"
    flow = tmp_path / ".github" / "workflows" / "ci.yml"
    action.parent.mkdir(parents=True)
    flow.parent.mkdir(parents=True)
    action.write_text(
        "runs:\n  using: composite\n  steps:\n"
        "    - uses: ./.github/actions/setup\n"  # a loop, which GitHub rejects, mustn't hang here
        "    - uses: actions/cache@v4\n"
    )
    flow.write_text(job("- uses: ./.github/actions/setup", PUBLISH))
    files = [Workflow.load(action, str(action)), Workflow.load(flow, str(flow))]
    link_local_calls(files)
    assert [f.line for f in check(files[1]) if f.rule_id == "WG011"] == [7]


# --- cache-mode: write for outsiders -------------------------------------------------------------

PR_HEAD = step("actions/checkout@v6", "ref: ${{ github.event.pull_request.head.sha }}")
TESTS = "- run: npm test"


OUTSIDER_EVENTS = [
    "pull_request_target",
    "issue_comment",
    "workflow_run",
    "issues",
    "discussion",
    "discussion_comment",
    "commit_comment",
    "watch",
    "fork",
]


@pytest.mark.parametrize("on", OUTSIDER_EVENTS)
@pytest.mark.parametrize("mode", ["write", "write-only"])
def test_outsiders_may_write_the_cache(on, mode):
    ((line, severity, message),) = wg011(job(TESTS, on=on, extra=f"cache-mode: {mode}"))
    assert (line, severity) == (6, Severity.MEDIUM)
    assert on in message and f"cache-mode: {mode}" in message


@pytest.mark.parametrize(
    ("on", "checkout"),
    [
        ("pull_request_target", PR_HEAD),
        ("workflow_run", step("actions/checkout@v6", "ref: ${{ github.event.workflow_run.head_sha }}")),
        ("pull_request_target", "- run: gh pr checkout ${{ github.event.number }}"),
        ("pull_request_target", "- run: git fetch origin pull/1/head && git checkout FETCH_HEAD"),
        (
            "pull_request_target",
            "- run: git checkout $SHA\n  env: {SHA: '${{ github.event.pull_request.head.sha }}'}",
        ),
        ("workflow_run", "- run: git checkout ${{ github.event.workflow_run.head_sha }}"),
        ("issue_comment", "- run: gh pr checkout ${{ github.event.issue.number }}"),
    ],
)
def test_high_when_the_job_checks_out_their_code(on, checkout):
    ((_, severity, _),) = wg011(job(checkout, on=on, extra="cache-mode: write"))
    assert severity == Severity.HIGH


def test_a_run_that_only_follows_pushes(tmp_path):
    folder = tmp_path / ".github" / "workflows"
    folder.mkdir(parents=True)
    (folder / "ci.yml").write_text("name: CI\n" + job(TESTS))
    after = job(TESTS, on="{workflow_run: {workflows: [CI]}}", extra="cache-mode: write")
    (folder / "after.yml").write_text(after)
    files = [Workflow.load(folder / name, str(folder / name)) for name in ("ci.yml", "after.yml")]
    link_local_calls(files)
    assert [f for f in check(files[1]) if f.rule_id == "WG011"] == []


def test_one_finding_for_the_workflows_cache_mode():
    text = job(TESTS, on="pull_request_target", top="cache-mode: write")
    text += "  b:\n    runs-on: x\n    steps:\n" + "\n".join(f"      {x}" for x in PR_HEAD.splitlines())
    ((line, severity, _),) = wg011(text)
    assert (line, severity) == (2, Severity.HIGH)


@pytest.mark.parametrize(
    ("on", "extra"),
    [
        ("push", "cache-mode: write"),
        ("pull_request", "cache-mode: write"),
        ("pull_request_target", ""),
        ("pull_request_target", "cache-mode: read"),
        (
            "pull_request_target",
            "cache-mode: write\nif: github.event.pull_request.head.repo.full_name == github.repository",
        ),
        ("issues", "cache-mode: write\nif: github.event.issue.author_association == 'OWNER'"),
        ("issues", "cache-mode: write\nif: github.event.issue.user.login == 'me'"),
        ("issues", "cache-mode: write\nif: github.actor == 'me'"),
        ("discussion_comment", "cache-mode: write\nif: github.event.comment.author_association == 'OWNER'"),
        ("[push, watch]", "cache-mode: write\nif: github.event_name == 'push'"),
        ("issue_comment", "cache-mode: write\nif: github.event.comment.author_association == 'OWNER'"),
    ],
)
def test_nothing_opened(on, extra):
    assert wg011(job(TESTS, on=on, extra=extra)) == []
