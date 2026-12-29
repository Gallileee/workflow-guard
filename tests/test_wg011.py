"""WG011: releases built from a cache, and outsiders' runs that may write one."""

import textwrap
import time

import pytest

from workflow_guard.calls import link_local_calls
from workflow_guard.model import Severity
from workflow_guard.rules import cache_poisoning, check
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


@pytest.mark.parametrize(
    ("up", "down", "expected"),
    [
        ("'dist-${{ matrix.os }}'", "pattern: dist-*", 1),
        ("'${{ matrix.os }}'", "name: dist", 1),
        ("'dist-${{ matrix.os }}-x64'", "name: dist-linux-x64", 1),
        ("'dist-${{ matrix.os }}'", "name: 'dist-${{ matrix.system }}'", 1),
        ("'d-${{ matrix.os }}'", "pattern: '{d-*,e-*}'", 1),
        ("'${{ matrix.os }}'", "", 1),
        ("dist-1", "pattern: 'dist-?'", 1),
        ("'test-results-${{ matrix.os }}'", "pattern: dist-*", 0),
        ("'test results for ${{ matrix.os }}'", "name: dist", 0),
        ("'dist-${{ matrix.os }}-logs'", "pattern: 'dist-*-zip'", 0),
        ("'dist-${{ matrix.os }}-logs'", "name: dist-linux", 0),
        ("'logs-${{ matrix.os }}'", "name: 'dist-${{ matrix.os }}'", 0),
    ],
)
def test_names_that_are_only_partly_known(up, down, expected):
    assert len(wg011(TWO_JOBS.format(up=up, needs="build", down=down))) == expected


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


# --- releases split over local actions and called workflows ---------------------------------------


def write(root, files: dict[str, str]) -> dict[str, Workflow]:
    """Write files under ``.github``: ``act_x`` is an action, ``wf_x`` a workflow."""
    loaded = {}
    for name, text in files.items():
        kind, _, short = name.partition("_")
        rel = f"actions/{short}/action.yml" if kind == "act" else f"workflows/{short}.yml"
        path = root / ".github" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))
        loaded[name] = Workflow.load(path, str(path))
    link_local_calls(list(loaded.values()))
    return loaded


def project(root, **files: str) -> dict[str, list[tuple[int, str]]]:
    """Each file's WG011 findings as (line, message)."""
    return {
        name: [(f.line, f.message) for f in check(wf) if f.rule_id == "WG011"]
        for name, wf in write(root, files).items()
    }


def composite(*steps: str, inputs: str = "") -> str:
    body = "\n".join(f"    {line}" for s in steps for line in s.splitlines())
    return f"{inputs}runs:\n  using: composite\n  steps:\n{body}\n"


def use(name: str, *inputs: str, cond: str = "") -> str:
    return step(f"./.github/actions/{name}", *inputs, cond=cond)


UPLOAD = step("actions/upload-artifact@v4", "name: dist")
DOWNLOAD = step("actions/download-artifact@v4", "name: dist")


def test_a_local_action_that_publishes(tmp_path):
    found = project(tmp_path, act_ship=composite(PUBLISH), wf_ci=job(CACHE, use("ship")))
    ((line, message),) = found["wf_ci"]
    assert line == 7
    assert "this job then publishes with 'npm publish' (in ./.github/actions/ship)" in message
    assert found["act_ship"] == []


def test_one_local_action_that_does_both(tmp_path):
    found = project(tmp_path, act_ship=composite(CACHE, PUBLISH), wf_ci=job(TESTS, use("ship")))
    assert [line for line, _ in found["wf_ci"]] == [8]


def test_a_local_action_that_publishes_before_it_restores(tmp_path):
    found = project(tmp_path, act_ship=composite(PUBLISH, CACHE), wf_ci=job(use("ship")))
    assert found["wf_ci"] == []


def test_local_actions_in_local_actions(tmp_path):
    found = project(
        tmp_path,
        act_inner=composite(CACHE),
        act_outer=composite(use("inner")),
        act_ship=composite(PUBLISH),
        act_release=composite(use("ship")),
        wf_ci=job(use("outer"), use("release")),
    )
    assert [line for line, _ in found["wf_ci"]] == [7]


SETUP = composite(
    step("actions/setup-node@v6", "cache: ${{ inputs.Cache }}"),
    inputs="inputs:\n  cache:\n    default: {default}\n",
)


@pytest.mark.parametrize(
    ("default", "passed", "expected"),
    [
        ("npm", [], 1),
        ("npm", ["cache: ''"], 0),
        ("npm", ["CACHE: ''"], 0),
        ("''", [], 0),
        ("''", ["cache: pnpm"], 1),
        ("''", ["cache: ${{ github.event_name == 'push' && 'npm' || '' }}"], 1),
        ("npm", ["cache: ${{ matrix.cache }}"], 0),
        ("npm", ["other: ''"], 1),
    ],
)
def test_the_inputs_of_a_local_action_decide(tmp_path, default, passed, expected):
    files = {"act_setup": SETUP.replace("{default}", default), "wf_ci": job(use("setup", *passed), PUBLISH)}
    assert len(project(tmp_path, **files)["wf_ci"]) == expected


@pytest.mark.parametrize(
    ("cond", "passed", "expected"),
    [
        ("inputs.publish == 'true'", ["publish: true"], 1),
        ("inputs.publish == 'true'", [], 0),
        ("inputs.publish", ["publish: false"], 1),  # the text 'false' is true
        ("inputs.publish == 'true'", ["publish: '${{ matrix.publish }}'"], 1),
        ("inputs.undeclared == 'true'", ["publish: true"], 0),
    ],
)
def test_an_input_that_turns_the_publish_on(tmp_path, cond, passed, expected):
    ship = composite(f"{PUBLISH}\n  if: {cond}", inputs="inputs:\n  publish:\n    default: 'false'\n")
    found = project(tmp_path, act_ship=ship, wf_ci=job(CACHE, use("ship", *passed)))
    assert len(found["wf_ci"]) == expected


def test_a_local_action_that_does_not_run_in_a_release(tmp_path):
    ship = use("ship", cond="github.event_name == 'pull_request'")
    assert project(tmp_path, act_ship=composite(PUBLISH), wf_ci=job(CACHE, ship))["wf_ci"] == []


def test_artifacts_passed_on_by_local_actions(tmp_path):
    named = "inputs:\n  name:\n    required: true\n"
    flow = """\
        on: push
        jobs:
          build:
            steps:
              - uses: actions/cache@v4
              - uses: ./.github/actions/up
                with: {name: NAME}
          release:
            needs: build
            steps:
              - uses: ./.github/actions/down
              - run: npm publish
        """
    files = {
        "act_up": composite(step("actions/upload-artifact@v4", "name: ${{ inputs.name }}"), inputs=named),
        "act_down": composite(DOWNLOAD),
    }
    assert [n for n, _ in project(tmp_path, **files, wf_ci=flow.replace("NAME", "dist"))["wf_ci"]] == [5]
    assert project(tmp_path, **files, wf_ci=flow.replace("NAME", "coverage"))["wf_ci"] == []


# A called workflow that builds with a cache, one that publishes what was built.
BUILD = job(CACHE, UPLOAD, on="workflow_call")
RELEASE = job(DOWNLOAD, PUBLISH, on="workflow_call")


def calls(build: str, release: str, on: str = "push", top: str = "") -> str:
    return f"on: {on}\n{top}\njobs:\n  build:\n{build}  release:\n    needs: build\n{release}"


def call(name: str, extra: str = "") -> str:
    return f"    uses: ./.github/workflows/{name}.yml\n" + (f"    {extra}\n" if extra else "")


def own(*steps: str) -> str:
    return "    steps:\n" + "".join(f"      {line}\n" for s in steps for line in s.splitlines())


def test_a_called_workflow_publishes_the_artifacts(tmp_path):
    found = project(tmp_path, wf_release=RELEASE, wf_ci=calls(own(CACHE, UPLOAD), call("release")))
    ((line, message),) = found["wf_ci"]
    assert line == 6
    assert "job 'release / a' publishes this job's artifacts with 'npm publish'" in message
    assert found["wf_release"] == []


def test_a_called_workflow_builds_with_a_cache(tmp_path):
    found = project(tmp_path, wf_build=BUILD, wf_ci=calls(call("build"), own(DOWNLOAD, PUBLISH)))
    ((line, message),) = found["wf_ci"]
    assert line == 5
    assert "actions/cache (in ./.github/workflows/build.yml) restores a cache" in message
    assert "job 'release' publishes this job's artifacts" in message
    assert found["wf_build"] == []


def test_one_called_workflow_builds_and_another_publishes(tmp_path):
    files = {"wf_build": BUILD, "wf_release": RELEASE, "wf_ci": calls(call("build"), call("release"))}
    found = project(tmp_path, **files)
    assert [(name, line) for name, hits in found.items() for line, _ in hits] == [("wf_ci", 5)]


def test_a_called_workflow_that_calls_another(tmp_path):
    outer = f"on: workflow_call\njobs:\n  inner:\n{call('build')}"
    found = project(
        tmp_path, wf_build=BUILD, wf_outer=outer, wf_ci=calls(call("outer"), own(DOWNLOAD, PUBLISH))
    )
    assert [(name, line) for name, hits in found.items() for line, _ in hits] == [("wf_ci", 5)]


def test_both_halves_in_a_called_workflow_are_reported_there_only(tmp_path):
    both = f"on: workflow_call\njobs:\n  release:\n{call('one')}"
    found = project(
        tmp_path,
        wf_one=job(CACHE, PUBLISH, on="workflow_call"),
        wf_both=both,
        wf_ci=calls(own(TESTS), call("both")),
    )
    assert [(name, line) for name, hits in found.items() for line, _ in hits] == [("wf_one", 7)]


def test_without_needs_the_artifacts_are_not_there_yet(tmp_path):
    text = calls(call("build"), own(DOWNLOAD, PUBLISH)).replace("    needs: build\n", "")
    assert project(tmp_path, wf_build=BUILD, wf_ci=text)["wf_ci"] == []


@pytest.mark.parametrize("extra", ["cache-mode: none", "if: github.event_name == 'pull_request'"])
def test_a_calling_job_that_restores_nothing(tmp_path, extra):
    text = calls(call("build", extra), own(DOWNLOAD, PUBLISH))
    assert project(tmp_path, wf_build=BUILD, wf_ci=text)["wf_ci"] == []


def test_the_calling_workflows_cache_mode_holds_for_the_called_one(tmp_path):
    text = calls(call("build"), own(DOWNLOAD, PUBLISH), top="cache-mode: none")
    assert project(tmp_path, wf_build=BUILD, wf_ci=text)["wf_ci"] == []


CALLED = """\
on:
  workflow_call:
    inputs:
      cache: {type: TYPE, default: DEFAULT}
jobs:
  a:
    steps:
      - uses: actions/setup-go@v6
        with: {cache: "${{ inputs.cache }}"}
      - run: npm publish
"""


@pytest.mark.parametrize(
    ("kind", "default", "passed", "expected"),
    [
        ("boolean", "false", "with: {cache: true}", 1),
        ("boolean", "true", "with: {cache: false}", 0),
        ("boolean", "true", "", 1),
        ("boolean", "false", "", 0),
        ("boolean", "false", "with: {cache: '${{ github.event_name == ''push'' }}'}", 1),
        ("string", "'false'", "with: {cache: 'true'}", 1),
        ("string", "'true'", "with: {cache: '${{ matrix.x }}'}", 0),
    ],
)
def test_the_inputs_a_checked_caller_passes(tmp_path, kind, default, passed, expected):
    callee = CALLED.replace("TYPE", kind).replace("DEFAULT", default)
    found = project(tmp_path, wf_called=callee, wf_ci=f"on: push\njobs:\n  x:\n{call('called', passed)}")
    assert [line for line, _ in found["wf_called"]] == [8] * expected
    assert found["wf_ci"] == []


def test_a_boolean_input_in_an_if(tmp_path):
    callee = CALLED.replace("TYPE", "boolean").replace("DEFAULT", "true")
    callee = callee.replace("- run: npm publish", "- {if: '!inputs.cache', run: npm publish}")
    text = f"on: push\njobs:\n  x:\n{call('called', 'with: {cache: true}')}"
    assert project(tmp_path, wf_called=callee, wf_ci=text)["wf_called"] == []


def test_a_caller_of_pull_requests_releases_nothing(tmp_path):
    callee = CALLED.replace("TYPE", "boolean").replace("DEFAULT", "true")
    text = f"on: pull_request\njobs:\n  x:\n{call('called')}"
    assert project(tmp_path, wf_called=callee, wf_ci=text)["wf_called"] == []


def test_loops_and_calls_that_multiply_end(tmp_path):
    files = {f"act_a{i}": composite(use(f"a{i + 1}"), use(f"a{i + 1}")) for i in range(20)}
    twice = "on: workflow_call\njobs:\n  x:\n{0}  y:\n    needs: x\n{0}"
    files |= {f"wf_w{i}": twice.format(call(f"w{i + 1}")) for i in range(20)}
    files["wf_w20"] = f"on: workflow_call\njobs:\n  x:\n{call('w0')}"  # and round again
    files["wf_ci"] = calls(call("w0") + "  own:\n" + own(CACHE, use("a0"), PUBLISH), call("w0"))
    loaded = write(tmp_path, files)
    start = time.perf_counter()
    found = {name: list(cache_poisoning(wf)) for name, wf in loaded.items()}
    assert time.perf_counter() - start < 5
    assert [name for name, hits in found.items() for _ in hits] == ["wf_ci"]


def test_a_caller_whose_own_caller_is_not_known(tmp_path):
    callee = CALLED.replace("TYPE", "boolean").replace("DEFAULT", "false")
    text = f"on: workflow_call\njobs:\n  x:\n{call('called', 'with: {cache: true}')}"
    assert [line for line, _ in project(tmp_path, wf_called=callee, wf_ci=text)["wf_called"]] == [8]


def test_a_calling_job_that_never_runs_passes_nothing(tmp_path):
    callee = CALLED.replace("TYPE", "boolean").replace("DEFAULT", "false")
    extra = "with: {cache: true}\n    if: github.event_name == 'pull_request'"
    text = f"on: push\njobs:\n  x:\n{call('called', extra)}"
    assert project(tmp_path, wf_called=callee, wf_ci=text)["wf_called"] == []


def test_an_action_does_not_see_the_inputs_of_its_caller(tmp_path):
    setup = composite(f"{CACHE}\n  if: inputs.publish == 'true'")
    inner = composite(use("setup"), PUBLISH, inputs="inputs:\n  publish:\n    default: 'true'\n")
    assert project(tmp_path, act_setup=setup, act_ship=inner, wf_ci=job(use("ship")))["wf_ci"] == []


def test_an_input_the_action_does_not_declare_is_not_known(tmp_path):
    ship = composite(f"{PUBLISH}\n  if: inputs.publish == 'true'")
    found = project(tmp_path, act_ship=ship, wf_ci=job(CACHE, use("ship", "publish: false")))
    assert len(found["wf_ci"]) == 1


def test_an_actions_inputs_are_text_whatever_type_it_names(tmp_path):
    inputs = "inputs:\n  publish:\n    type: boolean\n    default: false\n"
    ship = composite(f"{PUBLISH}\n  if: inputs.publish", inputs=inputs)
    assert len(project(tmp_path, act_ship=ship, wf_ci=job(CACHE, use("ship")))["wf_ci"]) == 1


def test_a_boolean_input_without_a_default_is_false(tmp_path):
    callee = CALLED.replace("TYPE, default: DEFAULT", "boolean")
    callee = callee.replace("${{ inputs.cache }}", "${{ !inputs.cache }}")
    found = project(tmp_path, wf_called=callee, wf_ci=f"on: push\njobs:\n  x:\n{call('called')}")
    assert [line for line, _ in found["wf_called"]] == [8]


def test_a_cache_after_the_upload_is_fine(tmp_path):
    build = job(UPLOAD, CACHE, on="workflow_call")
    text = calls(call("build"), own(DOWNLOAD, PUBLISH))
    assert project(tmp_path, wf_build=build, wf_ci=text)["wf_ci"] == []


def test_the_fixed_ends_of_a_name_do_not_overlap():
    text = TWO_JOBS.format(up="'dist-${{ matrix.os }}-dist-x'", needs="build", down="name: dist-x")
    assert wg011(text) == []
