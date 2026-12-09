"""GraphQL inputs shared by screening, enrichment, and single-repository checks."""

from datetime import timedelta

from github_collection import CachedGitHub, write_json
from github_screening import BASE_URL, add_months, is_human, parse_date


ACTOR = """
__typename login
... on User { databaseId }
... on Bot { databaseId }
"""
REPOSITORY_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    databaseId nameWithOwner url visibility isPrivate isFork isArchived
    description createdAt pushedAt stargazerCount forkCount
    owner { login }
    primaryLanguage { name }
    defaultBranchRef { name }
    licenseInfo { spdxId }
    issues(states: OPEN) { totalCount }
    pullRequests(states: OPEN) { totalCount }
    repositoryTopics(first: 100) {
      nodes { topic { name } }
      pageInfo { hasNextPage endCursor }
    }
  }
  rateLimit { cost remaining resetAt }
}
"""
REQUESTS_QUERY = """
query($query: String!, $after: String) {
  search(query: $query, type: ISSUE, first: 100, after: $after) {
    issueCount
    nodes {
      __typename
      ... on Issue {
        id number issueState: state createdAt closedAt
        author { ACTOR }
        comments { totalCount }
      }
      ... on PullRequest {
        id number pullRequestState: state createdAt closedAt mergedAt isDraft
        author { ACTOR }
        comments { totalCount }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
  rateLimit { cost remaining resetAt }
}
""".replace("ACTOR", ACTOR)
COMMITS_QUERY = """
query($owner: String!, $name: String!, $branch: String!,
      $since: GitTimestamp!, $until: GitTimestamp!, $after: String) {
  repository(owner: $owner, name: $name) {
    ref(qualifiedName: $branch) {
      target {
        ... on Commit {
          history(first: 100, since: $since, until: $until, after: $after) {
            nodes {
              oid authoredDate committedDate
              author { email user { databaseId login __typename } }
              parents { totalCount }
            }
            pageInfo { hasNextPage endCursor }
          }
        }
      }
    }
  }
  rateLimit { cost remaining resetAt }
}
"""
COMMENTS_QUERY = """
query($id: ID!, $after: String) {
  node(id: $id) {
    __typename
    ... on Issue {
      number
      comments(first: 100, after: $after) {
        nodes { databaseId createdAt author { ACTOR } }
        pageInfo { hasNextPage endCursor }
      }
    }
    ... on PullRequest {
      number
      comments(first: 100, after: $after) {
        nodes { databaseId createdAt author { ACTOR } }
        pageInfo { hasNextPage endCursor }
      }
    }
  }
  rateLimit { cost remaining resetAt }
}
""".replace("ACTOR", ACTOR)


def rest_actor(actor):
    if not actor:
        return None
    return {
        "id": actor.get("databaseId"), "login": actor.get("login") or "",
        "type": actor["__typename"],
    }


def next_cursor(connection, previous):
    info = connection["pageInfo"]
    if not info["hasNextPage"]:
        return None
    if not info["endCursor"] or info["endCursor"] == previous:
        raise RuntimeError("GraphQL eligibility pagination did not advance")
    return info["endCursor"]


def request_search(name, start, end, kind):
    inclusive_end = end - timedelta(seconds=1)
    return (
        f"repo:{name} is:{kind} created:{start.strftime('%Y-%m-%dT%H:%M:%SZ')}.."
        f"{inclusive_end.strftime('%Y-%m-%dT%H:%M:%SZ')} sort:created-asc"
    )


class GraphQLScreeningClient(CachedGitHub):
    def graphql(self, query, variables):
        response = self.request(
            "POST", BASE_URL + "/graphql", body={"query": query, "variables": variables},
        )
        return response["data"]["data"]

    def demand_counts(self, names, start, cohort_end):
        if not 1 <= len(names) <= 10:
            raise ValueError("Demand prefilter batches must contain 1-10 repositories")
        declarations = []
        fields = []
        variables = {}
        for index, name in enumerate(names):
            owner, repo_name = name.split("/")
            declarations.extend([
                f"$owner{index}: String!", f"$name{index}: String!",
                f"$issues{index}: String!", f"$prs{index}: String!",
            ])
            variables.update({
                f"owner{index}": owner, f"name{index}": repo_name,
                f"issues{index}": request_search(name, start, cohort_end, "issue"),
                f"prs{index}": request_search(name, start, cohort_end, "pr"),
            })
            fields.extend([
                f"repo{index}: repository(owner: $owner{index}, name: $name{index}) "
                "{ databaseId nameWithOwner isPrivate }",
                f"issues{index}: search(query: $issues{index}, type: ISSUE, first: 1) {{ issueCount }}",
                f"prs{index}: search(query: $prs{index}, type: ISSUE, first: 1) {{ issueCount }}",
            ])
        query = (
            "query(" + ", ".join(declarations) + ") {\n" + "\n".join(fields)
            + "\nrateLimit { cost remaining resetAt }\n}"
        )
        data = self.graphql(query, variables)
        output = {}
        for index, name in enumerate(names):
            repo = data[f"repo{index}"]
            if not repo or repo["databaseId"] is None or repo["isPrivate"]:
                raise RuntimeError("Demand prefilter repository is unavailable or not public")
            issues = data[f"issues{index}"]["issueCount"]
            prs = data[f"prs{index}"]["issueCount"]
            if any(type(n) is not int or n < 0 for n in (issues, prs)):
                raise RuntimeError("Demand prefilter returned invalid counts")
            output[name] = {
                "repository": repo["nameWithOwner"], "repo_id": repo["databaseId"],
                "all_opener_issues": issues, "all_opener_prs": prs,
                "total_requests_upper_bound": issues + prs,
                "start_inclusive": start.isoformat(), "end_exclusive": cohort_end.isoformat(),
            }
        return output

    def repository(self, name):
        owner, repo_name = name.split("/")
        repo = self.graphql(REPOSITORY_QUERY, {"owner": owner, "name": repo_name})["repository"]
        if not repo or repo["databaseId"] is None:
            raise RuntimeError("Repository unavailable in GraphQL")
        if repo["repositoryTopics"]["pageInfo"]["hasNextPage"]:
            raise RuntimeError("Repository topic metadata is incomplete")
        return {
            "id": repo["databaseId"], "full_name": repo["nameWithOwner"], "html_url": repo["url"],
            "visibility": repo["visibility"].lower(), "private": repo["isPrivate"],
            "fork": repo["isFork"], "archived": repo["isArchived"],
            "description": repo["description"], "created_at": repo["createdAt"],
            "pushed_at": repo["pushedAt"], "stargazers_count": repo["stargazerCount"],
            "forks_count": repo["forkCount"], "owner": {"login": repo["owner"]["login"]},
            "language": (repo["primaryLanguage"] or {}).get("name"),
            "default_branch": (repo["defaultBranchRef"] or {}).get("name"),
            "license": {"spdx_id": repo["licenseInfo"]["spdxId"]} if repo["licenseInfo"] else None,
            "open_issues_count": repo["issues"]["totalCount"] + repo["pullRequests"]["totalCount"],
            "topics": [n["topic"]["name"] for n in repo["repositoryTopics"]["nodes"]],
        }

    def outcome_requests(self, name, start, end):
        items = {}

        def interval(first, last, kind):
            query = request_search(name, first, last, kind)
            after = None
            seen = set()
            while True:
                connection = self.graphql(REQUESTS_QUERY, {"query": query, "after": after})["search"]
                if connection["issueCount"] >= 1000:
                    seconds = int((last - first).total_seconds())
                    if seconds < 2:
                        raise RuntimeError("GraphQL request search cannot be split below one second")
                    middle = first + timedelta(seconds=seconds // 2)
                    interval(first, middle, kind)
                    interval(middle, last, kind)
                    return
                expected_type = "Issue" if kind == "issue" else "PullRequest"
                state_field = "issueState" if kind == "issue" else "pullRequestState"
                for node in connection["nodes"]:
                    if not node or node["__typename"] != expected_type:
                        raise RuntimeError("GraphQL request search returned an unavailable item")
                    at = parse_date(node["createdAt"])
                    if not first <= at < last:
                        raise RuntimeError("GraphQL request search returned an out-of-interval item")
                    seen.add(node["id"])
                    item = {
                        "node_id": node["id"], "number": node["number"],
                        "state": "open" if node[state_field] == "OPEN" else "closed",
                        "created_at": node["createdAt"], "closed_at": node["closedAt"],
                        "user": rest_actor(node["author"]), "comments": node["comments"]["totalCount"],
                    }
                    if node["__typename"] == "PullRequest":
                        item["pull_request"] = {"merged_at": node["mergedAt"]}
                        item["draft"] = node["isDraft"]
                    items[item["number"]] = item
                after = next_cursor(connection, after)
                if after is None:
                    if len(seen) != connection["issueCount"]:
                        raise RuntimeError("GraphQL request count does not match paginated evidence")
                    return

        # Explicit types are required for reliable GitHub App issue search.
        interval(start, end, "issue")
        interval(start, end, "pr")
        return items

    def feature_activity(self, repo, cutoff, output):
        if not repo.get("default_branch"):
            raise RuntimeError("Cannot verify feature activity without a default branch")
        owner, name = repo["full_name"].split("/")
        start = add_months(cutoff, -12)
        variables = {
            "owner": owner, "name": name, "branch": "refs/heads/" + repo["default_branch"],
            "since": start.isoformat(), "until": cutoff.isoformat(), "after": None,
        }
        seen = set()
        contributors = set()
        human = unknown = 0
        page = 1
        while True:
            repository = self.graphql(COMMITS_QUERY, variables)["repository"]
            ref = repository.get("ref") if repository else None
            connection = (ref or {}).get("target", {}).get("history")
            if connection is None:
                raise RuntimeError("GraphQL default-branch history is unavailable")
            commits = []
            for node in connection["nodes"]:
                if not node:
                    raise RuntimeError("GraphQL omitted a commit")
                author = node["author"] or {}
                user = rest_actor(author.get("user"))
                commit = {
                    "sha": node["oid"], "author": user,
                    "parents": [{}] * node["parents"]["totalCount"],
                    "commit": {
                        "author": {"date": node["authoredDate"], "email": author.get("email") or ""},
                        "committer": {"date": node["committedDate"]},
                    },
                }
                commits.append(commit)
                if node["oid"] in seen:
                    continue
                seen.add(node["oid"])
                if not start <= parse_date(node["authoredDate"]) < cutoff or len(commit["parents"]) > 1:
                    continue
                if is_human(user):
                    human += 1
                    contributors.add(user["id"])
                elif not user or not user.get("id") or not user.get("type"):
                    unknown += 1
            write_json(
                output / repo["full_name"].replace("/", "__") / f"commits_{page}.json", commits,
            )
            after = next_cursor(connection, variables["after"])
            if after is None:
                break
            variables = dict(variables, after=after)
            page += 1
        return {
            "feature_human_commits": human, "feature_human_contributors": len(contributors),
            "unknown_commit_authors": unknown, "feature_commit_history_complete": True,
        }

    def comment_pages(self, item):
        after = None
        while True:
            node = self.graphql(COMMENTS_QUERY, {"id": item["node_id"], "after": after})["node"]
            if (
                not node or node["__typename"] not in ("Issue", "PullRequest")
                or node["number"] != item["number"]
            ):
                raise RuntimeError("GraphQL conversation thread is unavailable")
            connection = node["comments"]
            comments = []
            for comment in connection["nodes"]:
                if not comment or comment["databaseId"] is None:
                    raise RuntimeError("GraphQL conversation comment is unavailable")
                comments.append({
                    "id": comment["databaseId"], "created_at": comment["createdAt"],
                    "user": rest_actor(comment["author"]),
                })
            yield comments
            after = next_cursor(connection, after)
            if after is None:
                return
