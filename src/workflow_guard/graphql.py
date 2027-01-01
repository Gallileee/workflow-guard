"""Which permissions a GraphQL document needs, for ``github.graphql(...)`` and ``gh api graphql``.

GitHub has no table for GraphQL as it has for REST, only the schema. So a permission belongs to what
is read: the document is followed from type to type, and every type on the way is looked up::

    query { repository(...) { pullRequest(number: 1) {          pull-requests: read
      commits(last: 1) { nodes { commit {                       contents: read
        statusCheckRollup { state }                             checks: read, statuses: read

``graphql_types.py`` is the part of the schema that is known here. Anything outside of it is ``Unread``,
with its name: a wrong guess would break the workflow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import cache

from .flow import VALUE

_ISSUES, _PULLS, _CONTENTS = "issues:read", "pull-requests:read", "contents:read"
_DISCUSSIONS, _CHECKS, _STATUSES = "discussions:read", "checks:read", "statuses:read"
PARENT = "parent"
"""Goes with what it is read from: a label of an issue needs no more than the issue."""

SCOPES = {
    # every token may read these, or `permissions:` can't say it may
    **dict.fromkeys(("Query", "RateLimit", "PageInfo", "Repository", "App"), ""),
    **dict.fromkeys(("Actor", "User", "Bot", "Mannequin", "Organization", "RepositoryOwner"), ""),
    **dict.fromkeys(("Assignee", "RequestedReviewer"), ""),
    **dict.fromkeys(("Node", "IssueComment", "Label", "Milestone", "Reaction", "ReactionGroup"), PARENT),
    **dict.fromkeys(("Labelable", "Minimizable", "Reactable"), PARENT),
    **dict.fromkeys(("IssueTimelineItems", "PullRequestTimelineItems", "GitActor"), PARENT),
    **dict.fromkeys(("CrossReferencedEvent", "ConnectedEvent", "ClosedEvent", "LabeledEvent"), PARENT),
    "Issue": _ISSUES,
    **dict.fromkeys(
        ("PullRequest", "PullRequestReview", "PullRequestReviewThread", "PullRequestReviewComment"), _PULLS
    ),
    **dict.fromkeys(("PullRequestCommit", "PullRequestChangedFile", "ReviewRequest"), _PULLS),
    **dict.fromkeys(("IssueOrPullRequest", "ReferencedSubject", "SearchResultItem"), f"{_ISSUES} {_PULLS}"),
    "Closer": f"{_CONTENTS} {_PULLS}",
    **dict.fromkeys(("Discussion", "DiscussionComment", "DiscussionCategory"), _DISCUSSIONS),
    **dict.fromkeys(("GitObject", "Commit", "Tree", "TreeEntry", "Blob", "Tag", "Ref"), _CONTENTS),
    **dict.fromkeys(("Release", "ReleaseAsset"), _CONTENTS),
    **dict.fromkeys(("StatusCheckRollup", "StatusCheckRollupContext"), f"{_CHECKS} {_STATUSES}"),
    **dict.fromkeys(("CheckSuite", "CheckRun"), _CHECKS),
    **dict.fromkeys(("Status", "StatusContext"), _STATUSES),
    **dict.fromkeys(("WorkflowRun", "Workflow"), "actions:read"),
}
"""What reading an object of each type needs. A list of them (``IssueConnection``) needs the same."""

_OF_REPOSITORY = {"Label": _ISSUES, "Milestone": _ISSUES}
"""Those that go with their parent, asked for at the repository itself."""
_BY_ID = {"IssueComment": f"{_ISSUES} {_PULLS}"}
"""And asked for by their id: a comment is on an issue or a pull request."""

_DISCUSS, _CLOSE, _PULL = "discussions:write", "issues:write", "pull-requests:write"
_EITHER = f"{_CLOSE}|{_PULL}"
_CODE = f"contents:write {_PULL}"
MUTATIONS = {
    # by GitHub's documentation of `discussions: write`
    **dict.fromkeys(("createDiscussion", "updateDiscussion", "deleteDiscussion"), _DISCUSS),
    **dict.fromkeys(("closeDiscussion", "reopenDiscussion"), _DISCUSS),
    **dict.fromkeys(("addDiscussionComment", "updateDiscussionComment", "deleteDiscussionComment"), _DISCUSS),
    **dict.fromkeys(("markDiscussionCommentAsAnswer", "unmarkDiscussionCommentAsAnswer"), _DISCUSS),
    # measured: see docs/graphql-permissions.md
    **dict.fromkeys(("updateIssue", "closeIssue", "reopenIssue"), _CLOSE),
    **dict.fromkeys(("updatePullRequest", "closePullRequest", "reopenPullRequest"), _PULL),
    **dict.fromkeys(("addPullRequestReview", "addPullRequestReviewThreadReply"), _PULL),
    **dict.fromkeys(("resolveReviewThread", "unresolveReviewThread"), _CODE),
    **dict.fromkeys(("convertPullRequestToDraft", "markPullRequestReadyForReview"), _CODE),
    **dict.fromkeys(("mergePullRequest", "enablePullRequestAutoMerge", "disablePullRequestAutoMerge"), _CODE),
    "createCommitOnBranch": "contents:write",
    **dict.fromkeys(("minimizeComment", "unminimizeComment", "addReaction", "removeReaction"), _EITHER),
    **dict.fromkeys(("addComment", "addLabelsToLabelable", "removeLabelsFromLabelable"), _EITHER),
}
"""``|``: as the thing it is done to is an issue (or a comment on one) or a pull request. It could be a
discussion, too, which the query doesn't show. What isn't here wasn't measured."""


class Unread(Exception):
    """Why it can't be said what a document needs."""


@cache
def types() -> dict[str, dict[str, str | None]]:
    """The fields of each known type, with the type of those that have fields themselves."""
    from .graphql_types import TYPES

    known: dict[str, dict[str, str | None]] = {}
    for line in TYPES.splitlines():
        name, *fields = line.split()
        known[name] = {f: to or None for f, _, to in (each.partition(":") for each in fields)}
    return known


def wanted(text: str) -> dict[str, str]:
    """The permissions, as ``issues:read pull-requests:read``, each with what asks for it."""
    try:
        document = _Reader(text).document()
        return _Walk(document).needs()
    except RecursionError:
        raise Unread("the GraphQL query goes too deep") from None


# --- reading ----------------------------------------------------------------------------------------


@dataclass
class _Field:
    name: str
    inner: list[_Field | _Fragment] | None
    """What is selected of it; None if it has no braces."""


@dataclass
class _Fragment:
    on: str | None
    """The type it is for; None for the one around it."""
    inner: list[_Field | _Fragment]
    spread: str = ""
    """The name of a fragment written elsewhere."""


@dataclass
class _Document:
    operations: list[tuple[str, list[_Field | _Fragment]]] = field(default_factory=list)
    fragments: dict[str, _Fragment] = field(default_factory=dict)


_TOKEN = re.compile(
    r"""(?:[\s,\ufeff]|\#[^\n]*(?:\n|\Z))*(?:
        (?P<string>\"{3}(?:[^"\\]|\\.|"(?!""))*\"{3}|"(?!"")(?:[^"\\\n]|\\.)*")
      | (?P<number>-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
      | (?P<name>[A-Za-z_\0][\w\0]*)
      | (?P<mark>\.{3}|[{}()\[\]:=!|&@$])
      | (?P<end>\Z))""",
    re.VERBOSE | re.DOTALL | re.ASCII,
)
_CLOSES = {"(": ")", "[": "]", "{": "}"}


class _Reader:
    def __init__(self, text: str) -> None:
        self.tokens: list[tuple[str, str]] = []
        at = 0
        while not self.tokens or self.tokens[-1][0] != "end":
            found = _TOKEN.match(text, at)
            if found is None:
                raise self.error()
            self.tokens.append((found.lastgroup or "", found[found.lastgroup or 0]))
            at = found.end()
        self.at = 0

    @staticmethod
    def error() -> Unread:
        return Unread("the GraphQL query isn't understood")

    def next(self, *expected: str) -> str:
        """The next token, which has to be one of these marks, or a name if none are given."""
        kind, text = self.tokens[self.at]
        if text not in expected if expected else kind != "name":
            raise self.error()
        if not expected and VALUE in text:
            raise Unread("the GraphQL query is put together")
        self.at += 1
        return text

    def sees(self, *texts: str) -> bool:
        kind, text = self.tokens[self.at]
        return text in texts and kind != "string"

    def document(self) -> _Document:
        found = _Document()
        while self.tokens[self.at][0] != "end":
            kind = "query" if self.sees("{") else self.next()
            if kind == "fragment":
                name = self.next()
                self.next("on")
                on = self.next()
                self.extras()
                found.fragments[name] = _Fragment(on, self.selection())
            elif kind in ("query", "mutation"):
                if not self.sees("{", "(", "@"):
                    self.at += 1 if self.tokens[self.at][0] == "name" else 0
                self.extras()
                found.operations.append((kind, self.selection()))
            else:
                raise self.error()
        if not found.operations:
            raise self.error()
        return found

    def extras(self) -> None:
        """Arguments or variables, and directives: they say which objects, not what of them."""
        while self.sees("(", "@"):
            if self.sees("@"):
                self.at += 1
                self.next()
                continue
            open_: list[str] = []
            while True:
                kind, text = self.tokens[self.at]
                self.at += 1
                if kind == "end":
                    raise self.error()
                if kind == "mark" and text in _CLOSES:
                    open_.append(_CLOSES[text])
                elif kind == "mark" and text in _CLOSES.values() and text != open_.pop():
                    raise self.error()
                if not open_:
                    break

    def selection(self) -> list[_Field | _Fragment]:
        self.next("{")
        found: list[_Field | _Fragment] = []
        while not self.sees("}"):
            if self.sees("..."):
                self.at += 1
                found.append(self.fragment())
                continue
            if self.tokens[self.at][0] == "name" and self.tokens[self.at + 1] == ("mark", ":"):
                self.at += 2  # an alias
            name = self.next()
            self.extras()
            found.append(_Field(name, self.selection() if self.sees("{") else None))
        self.at += 1
        if not found:
            raise self.error()
        return found

    def fragment(self) -> _Fragment:
        on = None
        if self.sees("on"):
            self.at += 1
            on = self.next()
        elif not self.sees("{", "@"):
            name = self.next()
            self.extras()
            return _Fragment(None, [], name)
        self.extras()
        return _Fragment(on, self.selection())


# --- following ----------------------------------------------------------------------------------------


class _Walk:
    def __init__(self, document: _Document) -> None:
        self.document = document
        self.found: dict[str, str] = {}
        self.done: dict[tuple[str, str], bool] = {}
        """What ``fragment`` said of each named one, by the type it stood in."""

    def needs(self) -> dict[str, str]:
        for kind, selected in self.document.operations:
            if kind == "query":
                self.select("Query", selected)
            else:
                self.mutate(selected)
        self.found.pop("", None)
        return self.found

    def mutate(self, selected: list[_Field | _Fragment]) -> None:
        for each in selected:
            if not isinstance(each, _Field) or each.name not in MUTATIONS:
                name = each.name if isinstance(each, _Field) else "mutation"
                raise Unread(f"what GraphQL's {name} needs isn't known")
            self.found.setdefault(MUTATIONS[each.name], f"GraphQL's {each.name}")
            self.select(f"{each.name[0].upper()}{each.name[1:]}Payload", each.inner or [])

    def enter(self, name: str, parent: str) -> None:
        """An object of this type is read."""
        element = types()[name].get("nodes") if name.endswith("Connection") else name
        scope = SCOPES.get(element or "", "")  # a payload or an edge: what is in it counts
        if scope == PARENT:
            scope = ""
            if parent == "Repository":
                scope = _OF_REPOSITORY.get(element or "", "")
            elif parent == "Node":
                if element not in _BY_ID:
                    raise Unread(f"what GraphQL's {element} belongs to isn't known")
                scope = _BY_ID[element]
        self.found.setdefault(scope, f"GraphQL's {element}")

    def select(self, on: str, selected: list[_Field | _Fragment]) -> None:
        if not self.fields(on, selected) and on == "Node":
            raise Unread("what GraphQL's 'node' is isn't known")

    def fields(self, on: str, selected: list[_Field | _Fragment]) -> bool:
        """Follows what is selected of ``on``; whether a fragment names a type."""
        named = False
        for each in selected:
            if isinstance(each, _Fragment):
                named |= self.fragment(on, each)
            elif each.name != "__typename":
                if each.name not in types()[on]:
                    raise Unread(f"what GraphQL's {on}.{each.name} needs isn't known")
                to = types()[on][each.name]
                if (to is None) != (each.inner is None):
                    raise Unread(f"GraphQL's {on}.{each.name} isn't understood")
                if to is not None:
                    if to != "Node":
                        self.enter(to, on)
                    self.select(to, each.inner or [])
        return named

    def fragment(self, on: str, fragment: _Fragment) -> bool:
        if fragment.spread:
            if fragment.spread not in self.document.fragments:
                raise Unread(f"GraphQL's fragment '{fragment.spread}' isn't in sight")
            if (key := (fragment.spread, on)) not in self.done:
                self.done[key] = False  # in case it uses itself
                self.done[key] = self.fragment(on, self.document.fragments[fragment.spread])
            return self.done[key]
        if fragment.on is None or fragment.on == on:
            return self.fields(on, fragment.inner)
        if fragment.on not in types():
            raise Unread(f"what GraphQL's '{fragment.on}' needs isn't known")
        self.enter(fragment.on, on)
        self.select(fragment.on, fragment.inner)
        return True
