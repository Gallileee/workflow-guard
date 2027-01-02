"""What widely used actions and ``gh`` commands do with the GITHUB_TOKEN, for ``permissions.py``.

An action's code gets the token only through an input (given, or ``default: ${{ github.token }}`` in its
``action.yml``), an ``env:`` of the step, or the credentials ``actions/checkout`` left for git. The
tables were made from the ``action.yml`` files and READMEs of December 2026:

- ``SETUP``: gets a token at most to download tools from public repositories without a rate limit;
- ``TOKENLESS``: has no token of its own accord; what it does with one it is handed isn't known;
- ``ACTIONS``: needs the permissions given here.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

SETUP = frozenset(
    """
    actions-rs/toolchain actions/cache actions/cache/restore actions/cache/save actions/setup-dotnet
    actions/setup-go actions/setup-java actions/setup-node actions/setup-python actions/setup-ruby
    actions/upload-artifact actions/upload-artifact/merge actions/upload-pages-artifact
    aquasecurity/setup-trivy arduino/setup-protoc astral-sh/ruff-action astral-sh/setup-uv
    aws-actions/amazon-ecr-login azure/setup-helm azure/setup-kubectl browser-actions/setup-chrome
    bufbuild/buf-setup-action cachix/install-nix-action cargo-bins/cargo-binstall
    chocobo1/setup-ccache-action coursier/setup-action crazy-max/ghaction-setup-docker
    denoland/setup-deno determinatesystems/nix-installer-action docker/metadata-action
    docker/setup-buildx-action docker/setup-qemu-action dtolnay/rust-toolchain erlef/setup-beam
    extractions/setup-just foundry-rs/foundry-toolchain google-github-actions/setup-gcloud
    gradle/actions/wrapper-validation gradle/wrapper-validation-action hashicorp/setup-terraform
    haskell-actions/setup helm/kind-action hendrikmuhs/ccache-action homebrew/actions/setup-homebrew
    ilammy/msvc-dev-cmd ilammy/setup-nasm imranismail/setup-kustomize jdx/mise-action
    jlumbroso/free-disk-space julia-actions/setup-julia leafo/gh-actions-lua mamba-org/setup-micromamba
    maxim-lobanov/setup-xcode microsoft/setup-msbuild mlugg/setup-zig mozilla-actions/sccache-action
    msys2/setup-msys2 nixos/nix-installer-action nttld/setup-ndk nuget/setup-nuget oven-sh/setup-bun
    pnpm/action-setup pnpm/setup r-lib/actions/setup-r reviewdog/action-setup ruby/setup-ruby
    rui314/setup-mold sbt/setup-sbt seanmiddleditch/gha-setup-ninja shivammathur/setup-php
    sigstore/cosign-installer snok/install-poetry step-security/harden-runner subosito/flutter-action
    swatinem/rust-cache taiki-e/install-action terraform-linters/setup-tflint vampire/setup-wsl
    """.split()
)

TOKENLESS = frozenset(
    """
    1password/install-cli-action 1password/load-secrets-action abbbi/github-actions-tune
    actions/create-github-app-token aminya/setup-cpp ammaraskar/gcc-problem-matcher anchore/scan-action
    android-actions/setup-android andstor/file-existence-action appleboy/scp-action appleboy/ssh-action
    appleboy/telegram-action aws-actions/amazon-ecs-deploy-task-definition
    aws-actions/amazon-ecs-render-task-definition azure/webapps-deploy baptiste0928/cargo-install
    burnett01/rsync-deployments cachix/cachix-action conda-incubator/setup-miniconda crate-ci/typos
    crazy-max/ghaction-import-gpg crytic/slither-action cue-lang/setup-cue cypress-io/github-action
    davidanson/markdownlint-cli2-action dawidd6/action-send-mail easingthemes/ssh-deploy
    embarkstudios/cargo-deny-action expo/expo-github-action fjogeleit/http-request-action
    getsentry/action-release gittools/actions/gitversion/execute gittools/actions/gitversion/setup
    google-github-actions/deploy-cloudrun hadolint/hadolint-action hrishikesh-kadam/setup-lcov
    ibiqlik/action-yamllint julia-actions/julia-processcoverage julia-actions/julia-runtest
    juliangruber/read-file-action jurplel/install-qt-action ludeeus/action-shellcheck
    microsoft/playwright-github-action nick-fields/retry nick-invision/retry nwtgck/actions-netlify
    onaips/secrets-to-env-action pre-commit/action psf/black pypa/cibuildwheel
    r0adkll/upload-google-play ravsamhq/notify-slack-action reactivecircus/android-emulator-runner
    rharkor/caching-for-turbo rtcamp/action-slack-notify samkirkland/ftp-deploy-action
    sarisia/actions-status-discord shimataro/ssh-key-action slackapi/slack-github-action
    snyk/actions/docker sonarsource/sonarcloud-github-action sonarsource/sonarqube-scan-action
    stefanbuck/github-issue-parser tibdex/github-app-token timheuer/base64-to-file
    treosh/lighthouse-ci-action webfactory/ssh-agent whelk-io/maven-settings-xml-action
    """.split()
)


class Given(Protocol):
    """What a step gives its action."""

    def value(self, name: str) -> str | None:
        """An input as written, or None."""

    def events(self) -> set[str]:
        """The events that start the workflow."""


@dataclass(frozen=True)
class Action:
    needs: str | Callable[[Given], str]
    """``contents:write pull-requests:write``."""
    token: str = ""
    """The input with the token; ``$NAME`` for an ``env:``, "git" for the credentials of the checkout.
    "" when it isn't about this token (OIDC)."""
    default: bool = True
    """Without the input the action takes the GITHUB_TOKEN (for an ``env:``: it finds one all the same)."""


def about(issue: str, pull: str, both: str = "") -> Callable[[Given], str]:
    """An issue's or a pull request's own permission, or both when the events don't say which."""

    def needs(step: Given) -> str:
        return choose(step.events(), issue, pull) + (f" {both}" if both else "")

    return needs


_PULL_EVENTS = {"pull_request", "pull_request_target", "pull_request_review", "pull_request_review_comment"}
_NEUTRAL = {"workflow_dispatch", "schedule", "push", "repository_dispatch"}
"""Next to an event that is about issues or about pull requests, these are taken to do the same work."""


def choose(events: set[str], issue: str, pull: str) -> str:
    telling = events - _NEUTRAL
    if telling and telling <= _PULL_EVENTS:
        return pull
    return issue if telling == {"issues"} else f"{issue} {pull}"


def _on(name: str) -> Callable[[Given], bool]:
    return lambda step: (step.value(name) or "false").strip().lower() not in ("false", "never", "")


def _also(needs: str, **more: str) -> Callable[[Given], str]:
    """``needs``, and more for each input that is switched on (``_`` for ``-``)."""
    switches = {name.replace("_", "-"): extra for name, extra in more.items()}
    switches |= {name: extra for name, extra in more.items()}

    def all_of(step: Given) -> str:
        return " ".join([needs, *dict.fromkeys(e for name, e in switches.items() if _on(name)(step))])

    return all_of


def _oidc_unless(*others: str, only: tuple[str, ...] = ()) -> Callable[[Given], str]:
    """An OIDC token, unless the step signs in another way."""

    def needs(step: Given) -> str:
        if any(step.value(name) for name in others) or not all(step.value(name) for name in only):
            return ""
        return "id-token:write"

    return needs


def _registry(step: Given) -> str:
    registry = (step.value("registry") or "docker.io").strip().lower()
    known = re.match(
        r"(?:https?://)?(?:ghcr\.io|docker\.pkg\.github\.com|[\w-]+\.pkg\.github\.com)\b", registry
    )
    return "packages:write" if known or "${{" in registry or step.value("registry-auth") else ""


def _when(needs: str, more: str, **values: str) -> Callable[[Given], str]:
    """``needs``, and ``more`` if an input matches a pattern."""

    def all_of(step: Given) -> str:
        found = any(re.search(p, step.value(n.replace("_", "-")) or "") for n, p in values.items())
        return f"{needs} {more}" if found else needs

    return all_of


_COMMENT = about("issues:write", "pull-requests:write")
_RELEASE = _also(
    "contents:write", discussion_category_name="discussions:write", discussionCategory="discussions:write"
)
_CODEQL = "security-events:write contents:read actions:read packages:read"
_ATTEST = _also(
    "id-token:write attestations:write contents:read",
    push_to_registry="packages:write artifact-metadata:write",
)

ACTIONS: dict[str, tuple[Action, ...]] = {
    name: entry if isinstance(entry, tuple) else (entry,)
    for name, entry in {
        "actions/attest": Action(_ATTEST),
        "actions/attest-build-provenance": Action(_ATTEST),
        "actions/attest-sbom": Action(_ATTEST),
        "actions/checkout": Action("contents:read", "token"),
        "actions/configure-pages": Action("pages:write", "token"),
        "actions/create-release": Action("contents:write", "$GITHUB_TOKEN"),
        "actions/delete-package-versions": Action("packages:write", "token"),
        "actions/dependency-review-action": Action(
            _also("contents:read", comment_summary_in_pr="pull-requests:write"), "repo-token"
        ),
        "actions/deploy-pages": Action("pages:write id-token:write", "token"),
        "actions/download-artifact": Action("actions:read", "github-token", default=False),
        "actions/first-interaction": Action("issues:write pull-requests:write", "repo_token"),
        "actions/go-dependency-submission": Action("contents:write", "token"),
        # issues: a label that doesn't exist yet is created
        "actions/labeler": Action("contents:read pull-requests:write issues:write", "repo-token"),
        "actions/stale": Action(
            _also("issues:write pull-requests:write actions:write", delete_branch="contents:write"),
            "repo-token",
        ),
        "actions/upload-release-asset": Action("contents:write", "$GITHUB_TOKEN"),
        "ad-m/github-push-action": Action("contents:write", "github_token"),
        "amannn/action-semantic-pull-request": Action(
            _also("pull-requests:read", wip="statuses:write"), "$GITHUB_TOKEN"
        ),
        "ana06/get-changed-files": Action("contents:read pull-requests:read", "token"),
        "aquasecurity/trivy-action": Action(_when("", "contents:write", format=r"github|\$\{\{")),
        "aws-actions/configure-aws-credentials": Action(
            _oidc_unless("aws-access-key-id", "web-identity-token-file", only=("role-to-assume",))
        ),
        "azure/login": Action(_oidc_unless("creds", only=("client-id",))),
        "benc-uk/workflow-dispatch": Action("actions:write", "token"),
        "changesets/action": (
            Action("contents:write pull-requests:write", "github-token"),
            Action(_when("", "id-token:write", publish=r"\S")),
        ),
        "codecov/codecov-action": Action(_also("", use_oidc="id-token:write")),
        "codelytv/pr-size-labeler": Action("pull-requests:write issues:write", "GITHUB_TOKEN"),
        "crazy-max/ghaction-virustotal": Action("contents:write", "github_token"),
        "dawidd6/action-download-artifact": Action("actions:read", "github_token"),
        "dependabot/fetch-metadata": Action("contents:read pull-requests:read", "github-token"),
        "docker/bake-action": Action("contents:read", "github-token"),
        "docker/build-push-action": Action("contents:read", "github-token"),
        "docker/login-action": (
            Action(_registry, "password", default=False),
            Action(_registry, "registry-auth", default=False),
        ),
        "dorny/paths-filter": Action("contents:read pull-requests:read", "token"),
        "dorny/test-reporter": Action("checks:write contents:read actions:read", "token"),
        "endbug/add-and-commit": Action("contents:write", "git"),
        "enricomi/publish-unit-test-result-action": Action(
            "checks:write pull-requests:write contents:read issues:read actions:read", "github_token"
        ),
        "gallileee/workflow-guard": Action(""),
        "github/codeql-action/analyze": Action(_CODEQL, "token"),
        "github/codeql-action/autobuild": Action("", "token"),
        "github/codeql-action/init": Action(_CODEQL, "token"),
        "github/codeql-action/upload-sarif": Action(
            "security-events:write contents:read actions:read", "token"
        ),
        "gitrml/delete-workflow-runs": Action("actions:write contents:read", "token"),
        "golangci/golangci-lint-action": Action(
            _also("contents:read", only_new_issues="pull-requests:read"), "github-token"
        ),
        "google-github-actions/auth": Action(
            _oidc_unless("credentials_json", only=("workload_identity_provider",))
        ),
        "googleapis/release-please-action": Action(
            "contents:write pull-requests:write issues:write", "token"
        ),
        "google-github-actions/release-please-action": Action(
            "contents:write pull-requests:write issues:write", "token"
        ),
        "goreleaser/goreleaser-action": Action("contents:write", "$GITHUB_TOKEN"),
        "gradle/actions/setup-gradle": (
            Action(_when("", "contents:write", dependency_graph=r"submit|\$\{\{"), "github-token"),
            Action(
                _when("", "pull-requests:write", add_job_summary_as_pr_comment=r"always|fail|\$\{\{"),
                "github-token",
            ),
        ),
        "gradle/actions/dependency-submission": Action("contents:write", "github-token"),
        "helm/chart-releaser-action": Action("contents:write", "$CR_TOKEN"),
        "hmarr/auto-approve-action": Action("pull-requests:write", "github-token"),
        "idanho/comment-on-pr": Action(_COMMENT, "$GITHUB_TOKEN"),
        "jamesives/github-pages-deploy-action": Action("contents:write", "token"),
        "jwalton/gh-find-current-pr": Action("contents:read pull-requests:read", "github-token"),
        "kentaro-m/auto-assign-action": Action("pull-requests:write issues:write", "repo-token"),
        "marocchino/sticky-pull-request-comment": Action("pull-requests:write", "GITHUB_TOKEN"),
        "mathieudutour/github-tag-action": Action("contents:write", "github_token", default=False),
        "mikepenz/action-junit-report": Action(_also("checks:write", comment="pull-requests:write"), "token"),
        "mikepenz/release-changelog-builder-action": Action("contents:read pull-requests:read", "token"),
        "mshick/add-pr-comment": Action(_COMMENT, "repo-token"),
        "ncipollo/release-action": Action(_RELEASE, "token"),
        "ossf/scorecard-action": Action(
            _also(
                "contents:read actions:read checks:read issues:read pull-requests:read",
                publish_results="id-token:write",
            ),
            "repo_token",
        ),
        "peaceiris/actions-gh-pages": Action("contents:write", "github_token", default=False),
        "peter-evans/close-issue": Action("issues:write", "token"),
        "peter-evans/create-or-update-comment": Action(_COMMENT, "token"),
        "peter-evans/create-pull-request": Action("contents:write pull-requests:write issues:write", "token"),
        "peter-evans/find-comment": Action(about("issues:read", "pull-requests:read"), "token"),
        "peter-evans/repository-dispatch": Action("contents:write", "token"),
        "pypa/gh-action-pypi-publish": Action(_oidc_unless("password")),
        "release-drafter/release-drafter": Action(
            _also(
                "contents:write pull-requests:write issues:read", discussion_category_name="discussions:write"
            ),
            "token",
        ),
        "release-drafter/release-drafter/autolabeler": Action(
            "contents:read pull-requests:write issues:write", "token"
        ),
        "robinraju/release-downloader": Action("contents:read", "token"),
        "romeovs/lcov-reporter-action": Action("pull-requests:write", "github-token"),
        "softprops/action-gh-release": Action(_RELEASE, "token"),
        "stefanzweifel/git-auto-commit-action": Action("contents:write", "git"),
        "styfle/cancel-workflow-action": Action("actions:write", "access_token"),
        "super-linter/super-linter": Action(
            "contents:read packages:read statuses:write issues:write pull-requests:write", "$GITHUB_TOKEN"
        ),
        "svenstaro/upload-release-action": Action("contents:write", "repo_token"),
        "tauri-apps/tauri-action": Action("contents:write", "$GITHUB_TOKEN"),
        "technote-space/workflow-conclusion-action": Action("actions:read", "GITHUB_TOKEN"),
        "the-actions-org/workflow-dispatch": Action("actions:write", "token", default=False),
        "thollander/actions-comment-pull-request": Action("pull-requests:write", "github-token"),
        "tj-actions/changed-files": Action("contents:read pull-requests:read", "token"),
        "toshimaru/auto-author-assign": Action("pull-requests:write issues:write", "repo-token"),
        "unsplash/comment-on-pr": Action(_COMMENT, "$GITHUB_TOKEN"),
        "wagoid/commitlint-github-action": Action("contents:read pull-requests:read", "token"),
        "zizmorcore/zizmor-action": Action("security-events:write contents:read actions:read", "token"),
    }.items()
}

# --- gh -------------------------------------------------------------------------------------------------

_PULL, _ISSUE = "contents:read pull-requests:", "contents:read issues:"
CHECKS = "actions:read checks:read statuses:read"
"""What gh needs to list the checks of a pull request: with one of them missing it fails."""
PULL_FIELDS = frozenset(
    """
    additions author baseRefName body changedFiles closed closedAt comments commits createdAt deletions files
    headRefName headRefOid id isDraft labels mergeStateStatus mergeable mergedAt number reviewDecision reviews
    state title updatedAt url
    """.split()
)
"""The ``--json`` fields of ``gh pr view`` that need no more than the pull request and its commits."""
GH: dict[str, str] = {
    **dict.fromkeys(("pr list", "pr diff", "pr checkout"), _PULL + "read"),
    "pr status": _PULL + "read checks:read statuses:read",
    # the checks, each with the workflow run it is from
    **dict.fromkeys(("pr view", "pr checks"), _PULL + "read " + CHECKS),
    **dict.fromkeys(("pr close", "pr reopen", "pr review", "pr lock", "pr unlock"), _PULL + "write"),
    "pr comment": _PULL + "write",
    "pr edit": _PULL + "write issues:write",
    "pr create": _PULL + "write issues:write",
    "pr merge": "contents:write pull-requests:write",
    "pr ready": "contents:write pull-requests:write",  # measured: docs/graphql-permissions.md
    "pr update-branch": "contents:write pull-requests:write",
    **dict.fromkeys(("issue list", "issue status", "issue view"), _ISSUE + "read"),
    **{
        f"issue {verb}": _ISSUE + "write"
        for verb in (
            "close",
            "comment",
            "create",
            "delete",
            "edit",
            "lock",
            "pin",
            "reopen",
            "unlock",
            "unpin",
        )
    },
    **dict.fromkeys(("label list",), _ISSUE + "read"),
    **{f"label {verb}": _ISSUE + "write" for verb in ("clone", "create", "delete", "edit")},
    **dict.fromkeys(("release list", "release view", "release download"), "contents:read"),
    **{
        f"release {verb}": "contents:write" for verb in ("create", "delete", "delete-asset", "edit", "upload")
    },
    **dict.fromkeys(
        ("run list", "run view", "run watch", "run download"), "contents:read actions:read checks:read"
    ),
    **dict.fromkeys(("run cancel", "run delete", "run rerun"), "contents:read actions:write"),
    **dict.fromkeys(("workflow list", "workflow view"), "contents:read actions:read"),
    **dict.fromkeys(("workflow run", "workflow enable", "workflow disable"), "contents:read actions:write"),
    "cache list": "actions:read",
    "cache delete": "actions:write",
    **dict.fromkeys(("repo view", "repo clone"), "contents:read"),
    **dict.fromkeys(
        ("auth status", "auth setup-git", "auth login", "auth token", "config set", "version"), ""
    ),
    "attestation verify": "attestations:read",
}
