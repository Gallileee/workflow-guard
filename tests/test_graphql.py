"""The permissions a GraphQL document needs (graphql.py)."""

import time

import pytest

from workflow_guard.graphql import MUTATIONS, PARENT, SCOPES, Unread, types, wanted
from workflow_guard.permissions import SCOPES as PERMISSIONS

PULL = "query($n: Int!) { repository(owner: $o, name: $r) { pullRequest(number: $n) { %s } } }"
REPO = '{ repository(owner: "a", name: "b") { %s } }'


def needs(text):
    return " ".join(sorted(set(" ".join(wanted(text)).split())))


def test_the_tables_are_sound():
    for scope in (*SCOPES.values(), *MUTATIONS.values()):
        for each in scope.replace("|", " ").split() if scope != PARENT else ():
            assert each.split(":")[0] in PERMISSIONS and each.split(":")[1] in ("read", "write")
    known = types()
    assert set(SCOPES) <= set(known), "run scripts/graphql_types.py"
    for name, fields in known.items():
        for field, to in fields.items():
            assert to is None or to in known, (name, field)
    for name in MUTATIONS:
        assert f"{name[0].upper()}{name[1:]}Payload" in known


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (REPO % "id nameWithOwner", ""),
        ("query { viewer { login } rateLimit { remaining } }", ""),
        (PULL % "title author { login }", "pull-requests:read"),
        (
            PULL % "commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }",
            "checks:read contents:read pull-requests:read statuses:read",
        ),
        (PULL % "closingIssuesReferences(first: 9) { nodes { number } }", "issues:read pull-requests:read"),
        (
            PULL % "comments(first: 9) { nodes { body } } labels(first: 9) { nodes { name } }",
            "pull-requests:read",
        ),
        (REPO % "issues(first: 1) { totalCount }", "issues:read"),
        (REPO % "labels(first: 1) { nodes { name } }", "issues:read"),
        (REPO % "issueOrPullRequest(number: 1) { __typename }", "issues:read pull-requests:read"),
        (REPO % "discussion(number: 1) { id answer { body } }", "discussions:read"),
        (REPO % "latestRelease { tagName }", "contents:read"),
        (REPO % "object(expression: $e) { ... on Blob { text } }", "contents:read"),
        ("query($i: ID!) { node(id: $i) { ... on PullRequest { isDraft } } }", "pull-requests:read"),
        (
            "query($i: ID!) { node(id: $i) { id ... on IssueComment { body } } }",
            "issues:read pull-requests:read",
        ),
        ("{ search(query: $q, type: ISSUE, first: 1) { issueCount } }", "issues:read pull-requests:read"),
        (
            "mutation($i: AddDiscussionCommentInput!) { addDiscussionComment(input: $i) { comment { id url } } }",
            "discussions:write discussions:read",
        ),
        (
            "mutation { enablePullRequestAutoMerge(input: {pullRequestId: $p}) { clientMutationId } }",
            "contents:write pull-requests:write",
        ),
        (
            "mutation { resolveReviewThread(input: $i) { thread { id } } }",
            "contents:write pull-requests:read pull-requests:write",
        ),
        (
            "mutation { convertPullRequestToDraft(input: $i) { clientMutationId } }",
            "contents:write pull-requests:write",
        ),
        ("mutation { closePullRequest(input: $i) { clientMutationId } }", "pull-requests:write"),
        ("mutation { closeIssue(input: $i) { clientMutationId } }", "issues:write"),
        ("mutation { createCommitOnBranch(input: $i) { commit { oid } } }", "contents:read contents:write"),
        (
            "mutation { minimizeComment(input: $i) { minimizedComment { isMinimized } } }",
            "issues:write|pull-requests:write",
        ),
        ("mutation { addReaction(input: $i) { reaction { content } } }", "issues:write|pull-requests:write"),
    ],
)
def test_what_a_document_needs(text, expected):
    assert needs(text) == " ".join(sorted(expected.split()))


@pytest.mark.parametrize(
    "text",
    [
        "# { issues }\n" + REPO % "first: pullRequest(number: 1) @include(if: $x) { t: title } # }\n",
        REPO % "pullRequest(number: 1) { title } " + "# the end",
        'query Q($a: [Int!]! = [1, 2], $b: X = {c: "}"}) @d(e: ")") { repository(owner: "{\\"", name: """ } " """) '
        "{ pullRequest(number: -1.5e3) { title } } }",
        "fragment P on PullRequest { title ...Q } fragment Q on PullRequest { body ...P } "
        + REPO % "pullRequest(number: 1) { ...P }",
        "query A "
        + REPO % "id"
        + " query B "
        + REPO % "pullRequest(number: 1) { ... { id } ... @skip(if: $s) { title } }",
        "query { repository(owner: $o, name: $r) { pr_\0: pullRequest(number: \0) { title } } }",
    ],
)
def test_the_ways_to_write_it(text):
    assert needs(text) == "pull-requests:read"


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("", "understood"),
        ("x", "understood"),
        ("query {}", "understood"),
        ("query { repository(owner: 1 { id } }", "understood"),
        (REPO % "id" + " }", "understood"),
        (REPO % "id" + " %", "understood"),
        ("# x\n%", "understood"),
        ("{ repository(owner: [1)], name: 2) { id } }", "understood"),
        ((REPO % "id")[:-1], "understood"),
        ("subscription { x }", "understood"),
        ('{ repository(name: "', "understood"),
        (REPO % "pullRequest(number: 1) { \0 }", "put together"),
        (REPO % "\0", "put together"),
        ("\0", "put together"),
        (REPO % "pullRequest(number: 1) { ...F }", "'F'"),
        (REPO % "pullRequest(number: 1) { ...\0 }", "put together"),
        (PULL % "projectItems(first: 1) { nodes { id } }", "PullRequest.projectItems"),
        (PULL % "... on Sponsor { id }", "'Sponsor'"),
        (REPO % "issues", "Repository.issues"),
        (REPO % "id { x }", "Repository.id"),
        ("query($i: ID!) { node(id: $i) { id } }", "'node'"),
        ("{ search(query: $q, type: DISCUSSION, first: 1) { discussionCount } }", "discussionCount"),
        ("fragment F on Node { id } query($i: ID!) { node(id: $i) { ...F ...F } }", "'node'"),
        ("query($i: ID!) { node(id: $i) { ... on Label { name } } }", "Label"),
        ("mutation { transferIssue(input: $i) { clientMutationId } }", "transferIssue"),
        ("mutation { addDiscussionComment(input: $i) { nothing } }", "AddDiscussionCommentPayload.nothing"),
        (
            "mutation { addDiscussionComment(input: $i) { clientMutationId } deleteIssue(input: $i) { x } }",
            "deleteIssue",
        ),
    ],
)
def test_what_isnt_known_is_said(text, why):
    with pytest.raises(Unread, match=why):
        wanted(text)


def test_deep_and_doubling_documents_end_soon():
    began = time.perf_counter()
    doubling = "".join(f"fragment F{i} on PullRequest {{ ...F{i + 1} ...F{i + 1} }} " for i in range(60))
    doubling += "fragment F60 on PullRequest { title } " + REPO % "pullRequest(number: 1) { ...F0 }"
    assert needs(doubling) == "pull-requests:read"
    by_id = "".join(f"fragment F{i} on Node {{ ...F{i + 1} ...F{i + 1} }} " for i in range(60))
    by_id += "fragment F60 on Node { ... on Issue { title } } { node(id: 1) { ...F0 } }"
    assert needs(by_id) == "issues:read"
    for text in ("{ node(id: 1) " * 50_000, "{" + "#," * 50_000 + "\n%"):
        with pytest.raises(Unread):
            wanted(text)
    assert time.perf_counter() - began < 2
