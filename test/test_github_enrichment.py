from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from github_collection import write_json
from github_enrichment import (
    apply_manual_reviews, demand_rejection, discover_candidates, prefiltered_candidates,
    validate_positive, verify_neglect,
)


START = datetime(2024, 11, 1, tzinfo=timezone.utc)
COHORT_END = datetime(2025, 4, 1, tzinfo=timezone.utc)
USER = {"id": 1, "login": "opener", "type": "User"}
OTHER = {"id": 2, "login": "responder", "type": "User"}


def issue(number, **changes):
    value = {
        "number": number, "node_id": f"node-{number}", "created_at": START.isoformat(),
        "closed_at": None, "user": USER, "comments": 0,
    }
    value.update(changes)
    return value


class EnrichmentTests(unittest.TestCase):
    def test_batch_counts_only_reject_below_five_and_never_treat_totals_as_humans(self):
        self.assertIsNone(demand_rejection(None))
        demand = {"repository": "a/b", "repo_id": 1, "total_requests_upper_bound": 4}
        row = demand_rejection(demand)
        self.assertEqual(row["status"], "insufficient_evidence")
        self.assertIsNone(row["eligible_requests"])
        self.assertFalse(row["request_cohort_complete"])
        self.assertIsNone(demand_rejection(dict(demand, total_requests_upper_bound=5)))

    def test_prefilter_batches_partial_tail_and_falls_back_on_unknowns(self):
        client = Mock(wait_until={"graphql": 0})
        client.demand_counts.side_effect = [
            {"a/b": {"total_requests_upper_bound": 4}, "c/d": {"total_requests_upper_bound": 5}},
            RuntimeError("Partial data"),
        ]
        rows = list(prefiltered_candidates(
            client, iter(["a/b", "c/d", "e/f"]), START, COHORT_END, 2,
        ))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][1]["total_requests_upper_bound"], 4)
        self.assertEqual(rows[1][1]["total_requests_upper_bound"], 5)
        self.assertEqual(rows[2], ("e/f", None))
        self.assertEqual(client.demand_counts.call_args.args[0], ["e/f"])

    def test_prefilter_does_not_wait_on_graphql_if_that_budget_is_exhausted(self):
        client = Mock(wait_until={"graphql": float("inf")})
        self.assertEqual(list(prefiltered_candidates(
            client, ["a/b"], START, COHORT_END, 10,
        )), [("a/b", None)])
        client.demand_counts.assert_not_called()
        self.assertEqual(list(prefiltered_candidates(
            client, ["a/b"], START, COHORT_END, 0,
        )), [("a/b", None)])

    def test_positive_is_recounted_from_saved_sources_not_trusted_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            folder = output / "a__b"
            write_json(folder / "repo.json", {
                "id": 1, "full_name": "a/b", "private": False, "visibility": "public",
                "fork": False, "language": "Python", "stargazers_count": 500,
                "created_at": "2020-01-01T00:00:00Z",
            })
            write_json(folder / "commits_1.json", [
                {"sha": str(n), "author": USER, "parents": [],
                 "commit": {"author": {"date": "2024-01-01T00:00:00Z"}}}
                for n in range(30)
            ])
            items = [issue(n) for n in range(5)]
            write_json(folder / "issues_1.json", items)
            write_json(folder / "neglect_evidence.json", {
                "verification_complete": True, "requests": items,
                "checked_conversation_comments": [], "checked_pr_reviews": [],
            })
            row = {
                "repository": "a/b", "repo_id": 1, "feature_commit_history_complete": True,
                "request_cohort_complete": True, "feature_human_commits": 30,
                "feature_human_contributors": 1, "eligible_requests": 5, "neglected_requests": 5,
            }
            validate_positive(output, row, START, COHORT_END)
            self.assertTrue(row["saved_evidence_revalidated"])
            row["neglected_requests"] = 4
            with self.assertRaisesRegex(ValueError, "70%"):
                validate_positive(output, row, START, COHORT_END)

    def test_manual_coursework_exclusion_cannot_remain_eligible(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_json(output / "manual_review.json", {"reviews": {
                "a/course": {"decision": "excluded", "reason": "Teaching material"},
                "a/software": {"decision": "approved", "reason": "Software project"},
            }})
            state = {"results": [
                {"repository": "A/Course", "status": "eligible", "reasons": []},
                {"repository": "a/software", "status": "eligible"},
                {"repository": "a/unreviewed", "status": "eligible"},
            ]}
            apply_manual_reviews(state, output)
            self.assertEqual(state["results"][0]["status"], "ineligible")
            self.assertEqual(state["results"][1]["manual_type_review"]["decision"], "approved")
            self.assertEqual(state["results"][2]["manual_type_review"]["decision"], "pending")

    def test_exact_seventy_percent_and_closed_on_day_ninety(self):
        closed = (START + timedelta(days=90)).isoformat()
        items = [issue(n, closed_at=closed if n > 7 else None) for n in range(1, 11)]
        client = Mock()
        client.reviews.return_value = []
        result = verify_neglect(client, items, "a/b", START, COHORT_END)
        self.assertEqual(result["status"], "positive")
        self.assertEqual(result["neglected_requests"], 7)
        self.assertEqual(result["eligible_requests"], 10)
        items[6]["closed_at"] = closed
        result = verify_neglect(client, items, "a/b", START, COHORT_END)
        self.assertEqual(result["status"], "below_neglect_threshold")

    def test_unknown_bot_and_out_of_cohort_openers_do_not_enter_denominator(self):
        client = Mock()
        client.reviews.return_value = []
        items = [issue(n) for n in range(5)]
        items.extend([
            issue(10, user=None), issue(11, user={**OTHER, "type": "Bot"}),
            issue(12, created_at=COHORT_END.isoformat()),
            issue(13, created_at=(START - timedelta(seconds=1)).isoformat()),
        ])
        result = verify_neglect(client, items, "a/b", START, COHORT_END)
        self.assertEqual(result["eligible_requests"], 5)
        self.assertEqual(result["neglected_requests"], 5)
        self.assertEqual(result["status"], "positive")
        result = verify_neglect(client, items[:4], "a/b", START, COHORT_END)
        self.assertEqual(result["status"], "insufficient_evidence")

    def test_other_human_response_boundaries_bots_self_and_nested_review_results(self):
        client = Mock()
        items = [issue(n, comments=3 if n == 1 else 0) for n in range(1, 11)]
        items[1]["pull_request"] = {}
        items[2]["pull_request"] = {}
        deadline = (START + timedelta(days=30)).isoformat()
        client.rest_pages.return_value = iter([
            [{"id": 1, "user": USER, "created_at": START.isoformat()},
             {"id": 2, "user": {**OTHER, "type": "Bot"}, "created_at": deadline}],
            [{"id": 3, "user": OTHER, "created_at": deadline}],
        ])
        client.reviews.return_value = [
            {"databaseId": 1, "pr_number": 2, "submittedAt": deadline, "state": "COMMENTED",
             "author": {"databaseId": 2, "__typename": "User", "login": "reviewer"}},
            {"databaseId": 2, "pr_number": 3, "state": "COMMENTED",
             "submittedAt": (START + timedelta(days=30, seconds=1)).isoformat(),
             "author": {"databaseId": 2, "__typename": "User", "login": "reviewer"}},
        ]
        result = verify_neglect(client, items, "a/b", START, COHORT_END)
        self.assertEqual(result["neglected_requests"], 8)
        evidence = {r["number"]: r for r in result["requests"]}
        self.assertFalse(evidence[1]["neglected"])
        self.assertFalse(evidence[2]["neglected"])
        self.assertTrue(evidence[3]["neglected"])
        self.assertEqual({i["number"] for i in client.reviews.call_args.args[0]}, {2, 3})

    def test_graphql_merge_timestamp_can_disqualify_an_otherwise_open_pr(self):
        client = Mock()
        items = [issue(n, pull_request={}) for n in range(1, 6)]

        def reviews(prs):
            for item in prs[:2]:
                item["pull_request"]["merged_at"] = (START + timedelta(days=90)).isoformat()
            return []

        client.reviews.side_effect = reviews
        result = verify_neglect(client, items, "a/b", START, COHORT_END)
        self.assertEqual(result["neglected_requests"], 3)
        self.assertEqual(result["status"], "below_neglect_threshold")

    def test_missing_comment_page_cannot_be_a_positive(self):
        client = Mock()

        def missing_page():
            yield []
            raise RuntimeError("Unavailable comments")

        client.rest_pages.return_value = missing_page()
        with self.assertRaisesRegex(RuntimeError, "Unavailable"):
            verify_neglect(client, [issue(n, comments=1) for n in range(5)],
                           "a/b", START, COHORT_END)

    def test_search_shards_over_one_thousand_and_excludes_original_ids_and_names(self):
        client = Mock()
        client.request.side_effect = [
            {"data": {"total_count": 1001, "items": []}},
            {"data": {"total_count": 2, "items": [
                {"id": 1, "full_name": "renamed/original"},
                {"id": 2, "full_name": "new/positive"},
            ]}, "next": None},
            {"data": {"total_count": 2, "items": [
                {"id": 3, "full_name": "OLD/NAME"}, {"id": 2, "full_name": "new/positive"},
            ]}, "next": None},
            {"data": {"total_count": 0, "items": []}, "next": None},
            {"data": {"total_count": 0, "items": []}, "next": None},
        ]
        self.assertEqual(list(discover_candidates(client, {1}, {"old/name"})), ["new/positive"])
        queries = [c.kwargs["params"]["q"] for c in client.request.call_args_list]
        self.assertIn("stars:10101..20000", queries[1])
        self.assertIn("stars:200..10100", queries[2])


if __name__ == "__main__":
    unittest.main()
