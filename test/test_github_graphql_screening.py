from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from github_enrichment import choose_graphql
from github_graphql_screening import GraphQLScreeningClient


START = datetime(2024, 11, 1, tzinfo=timezone.utc)
END = datetime(2025, 7, 1, tzinfo=timezone.utc)
USER = {"databaseId": 1, "login": "person", "__typename": "User"}


def connection(nodes, after=None, **extra):
    return {
        "nodes": nodes, "pageInfo": {"hasNextPage": after is not None, "endCursor": after},
        **extra,
    }


def issue(number, **changes):
    value = {
        "__typename": "Issue", "id": f"node-{number}", "number": number,
        "createdAt": START.isoformat(), "closedAt": None, "author": USER,
        "comments": {"totalCount": 0},
    }
    state = changes.pop("state", "OPEN")
    value.update(changes)
    value["issueState" if value["__typename"] == "Issue" else "pullRequestState"] = state
    return value


class GraphQLScreeningTests(unittest.TestCase):
    def client(self, responses):
        client = GraphQLScreeningClient("fake-token", "unused")
        client.graphql = Mock(side_effect=responses)
        return client

    def test_batch_demand_counts_use_separate_types_and_cannot_accept_a_repository(self):
        client = self.client([{
            "repo0": {"databaseId": 1, "nameWithOwner": "a/b", "isPrivate": False},
            "issues0": {"issueCount": 3}, "prs0": {"issueCount": 1},
            "repo1": {"databaseId": 2, "nameWithOwner": "c/d", "isPrivate": False},
            "issues1": {"issueCount": 4}, "prs1": {"issueCount": 1},
        }])
        counts = client.demand_counts(["a/b", "c/d"], START, END)
        client.graphql.assert_called_once()
        self.assertEqual(counts["a/b"]["total_requests_upper_bound"], 4)
        self.assertEqual(counts["c/d"]["total_requests_upper_bound"], 5)
        query, variables = client.graphql.call_args.args
        self.assertIn("is:issue", variables["issues0"])
        self.assertIn("is:pr", variables["prs0"])
        self.assertIn("..2025-06-30T23:59:59Z", variables["prs0"])
        self.assertIn("rateLimit", query)

    def test_missing_or_unavailable_batch_count_is_an_error_not_zero(self):
        for data in (
            {"repo0": None},
            {"repo0": {"databaseId": 1, "nameWithOwner": "a/b", "isPrivate": False},
             "issues0": {"issueCount": 0}},
        ):
            with self.subTest(data=data), self.assertRaises((RuntimeError, KeyError)):
                self.client([data]).demand_counts(["a/b"], START, END)

    def test_request_search_paginates_both_types_and_maps_merged_state(self):
        pr = issue(2, __typename="PullRequest", state="MERGED", isDraft=False,
                   mergedAt="2024-12-01T00:00:00Z")
        client = self.client([
            {"search": connection([issue(1)], "next", issueCount=2)},
            {"search": connection([issue(3)], issueCount=2)},
            {"search": connection([pr], issueCount=1)},
        ])
        items = client.outcome_requests("a/b", START, END)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[1]["user"]["id"], 1)
        self.assertEqual(items[1]["state"], "open")
        self.assertEqual(items[2]["state"], "closed")
        self.assertEqual(items[2]["pull_request"]["merged_at"], pr["mergedAt"])
        self.assertEqual(client.graphql.call_args_list[1].args[1]["after"], "next")
        self.assertIn("is:pr", client.graphql.call_args.args[1]["query"])
        self.assertIn("created:2024-11-01T00:00:00Z..2025-06-30T23:59:59Z",
                      client.graphql.call_args.args[1]["query"])

    def test_search_splits_before_the_thousand_item_cap(self):
        midpoint = START + timedelta(seconds=int((END - START).total_seconds()) // 2)
        client = self.client([
            {"search": connection([], issueCount=1000)},
            {"search": connection([issue(1)], issueCount=1)},
            {"search": connection([issue(2, createdAt=midpoint.isoformat())], issueCount=1)},
            {"search": connection([], issueCount=0)},
        ])
        self.assertEqual(set(client.outcome_requests("a/b", START, END)), {1, 2})
        self.assertIn(midpoint.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      client.graphql.call_args_list[2].args[1]["query"])

    def test_missing_search_nodes_or_nonadvancing_cursors_never_complete(self):
        for response in (
            {"search": connection([issue(1)], issueCount=2)},
            {"search": connection([None], issueCount=1)},
            {"search": {"nodes": [], "issueCount": 1,
                        "pageInfo": {"hasNextPage": True, "endCursor": None}}},
        ):
            with self.subTest(response=response), self.assertRaises(RuntimeError):
                self.client([response]).outcome_requests("a/b", START, END)

    def test_feature_history_preserves_original_authored_time_identity_and_merge_rules(self):
        def commit(sha, **changes):
            return dict(
                oid=sha, authoredDate="2024-01-01T00:00:00Z",
                committedDate="2024-02-01T00:00:00Z", author={"user": USER},
                parents={"totalCount": 1}, **changes,
            )

        human = commit("human")
        merge = dict(commit("merge"), parents={"totalCount": 2})
        unknown = dict(commit("unknown"), author={"user": None, "email": "unlinked@example.test"})
        bot = dict(commit("bot"), author={"user": dict(USER, login="renovate")})
        end = dict(commit("end"), authoredDate=START.isoformat())
        client = self.client([
            {"repository": {"ref": {"target": {
                "history": connection([human, merge], "next"),
            }}}},
            {"repository": {"ref": {"target": {
                "history": connection([human, unknown, bot, end]),
            }}}},
        ])
        with tempfile.TemporaryDirectory() as directory:
            row = client.feature_activity(
                {"full_name": "a/b", "default_branch": "main"}, START, Path(directory),
            )
            self.assertEqual(len(list((Path(directory) / "a__b").glob("commits_*.json"))), 2)
            cache = Path(directory) / "a__b" / "commits_2.json"
            pages = json.loads(cache.read_text(encoding="utf-8"))
            self.assertEqual(pages[1]["commit"]["author"]["email"], "unlinked@example.test")
        self.assertEqual(row["feature_human_commits"], 1)
        self.assertEqual(row["feature_human_contributors"], 1)
        self.assertEqual(row["unknown_commit_authors"], 1)
        self.assertTrue(row["feature_commit_history_complete"])
        self.assertEqual(client.graphql.call_args.args[1]["branch"], "refs/heads/main")

    def test_conversation_comments_paginate_and_preserve_bot_types(self):
        client = self.client([
            {"node": {"__typename": "PullRequest", "number": 2, "comments": connection([
                {"databaseId": 1, "createdAt": START.isoformat(), "author": USER},
            ], "next")}},
            {"node": {"__typename": "PullRequest", "number": 2, "comments": connection([
                {"databaseId": 2, "createdAt": START.isoformat(),
                 "author": dict(USER, __typename="Bot", databaseId=2)},
            ])}},
        ])
        pages = list(client.comment_pages({"number": 2, "node_id": "node-2"}))
        self.assertEqual(len(pages), 2)
        self.assertEqual(pages[1][0]["user"]["type"], "Bot")
        self.assertEqual(client.graphql.call_args.args[1]["after"], "next")
        with self.assertRaisesRegex(RuntimeError, "unavailable"):
            list(self.client([{"node": None}]).comment_pages({"number": 2, "node_id": "node-2"}))

    @patch("github_enrichment.time.time", return_value=100)
    def test_transport_uses_available_budget_and_alternates_when_both_free(self, now):
        client = Mock(wait_until={"core": 200, "graphql": 0})
        self.assertTrue(choose_graphql(client, False))
        client.wait_until = {"core": 0, "graphql": 200}
        self.assertFalse(choose_graphql(client, True))
        client.wait_until = {"core": 0, "graphql": 0}
        self.assertTrue(choose_graphql(client, True))
        self.assertFalse(choose_graphql(client, False))


if __name__ == "__main__":
    unittest.main()
