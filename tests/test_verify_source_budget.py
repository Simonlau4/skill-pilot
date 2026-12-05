"""Offline tests ensuring verify_source respects candidate, commit, and wall-clock budgets."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from skill_pilot.sources import github
from skill_pilot.store import git_tree


class VerifySourceBudgetTests(unittest.TestCase):
    def _make_skill(self, td: str, extra_fm: str = "") -> Path:
        skill_dir = Path(td) / "space home" / "cleanup"
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: cleanup\ndescription: demo\n{extra_fm}---\n# Demo\n",
            encoding="utf-8",
        )
        return skill_dir

    def test_candidate_and_commit_caps_bound_api_calls(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-cap-") as td:
            skill_dir = self._make_skill(td)
            fake_items = [
                {"repository": {"full_name": f"org/repo-{i}"}, "path": "skills/cleanup/SKILL.md"}
                for i in range(10)
            ]
            seen_repos: set[str] = set()
            commit_calls = 0

            def fake_api(endpoint: str):
                nonlocal commit_calls
                if "/commits?" in endpoint:
                    repo = endpoint.split("/commits?")[0].removeprefix("repos/")
                    seen_repos.add(repo)
                    return [{"sha": f"sha-{j}"} for j in range(50)]
                if "/git/commits/" in endpoint:
                    commit_calls += 1
                    return {"tree": {"sha": "root-tree"}}
                if "/git/trees/" in endpoint:
                    return {"tree": [{"path": "skills", "type": "tree", "sha": "t1"},
                                     {"path": "cleanup", "type": "tree", "sha": "non-matching"}]}
                raise AssertionError(f"unexpected endpoint {endpoint}")

            with mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=fake_api):
                res = github.verify_source(skill_dir, "cleanup", max_candidates=2, max_commits=3, budget_seconds=60.0)

            self.assertEqual(res["source"], "自制")
            self.assertEqual(len(seen_repos), 2)
            self.assertEqual(commit_calls, 6)

    def test_wall_clock_budget_stops_long_lookup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-time-") as td:
            skill_dir = self._make_skill(td)
            fake_items = [
                {"repository": {"full_name": f"org/repo-{i}"}, "path": "SKILL.md"}
                for i in range(5)
            ]
            ticks = iter([100.0, 100.5, 130.0, 131.0, 132.0])
            api_calls = 0

            def fake_api(endpoint: str):
                nonlocal api_calls
                api_calls += 1
                if "/commits?" in endpoint:
                    return [{"sha": "sha-1"}, {"sha": "sha-2"}]
                return {"tree": {"sha": "different-tree"}}

            with mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=fake_api), \
                 mock.patch.object(github.time, "monotonic", side_effect=lambda: next(ticks, 200.0)):
                res = github.verify_source(skill_dir, "cleanup", max_candidates=5, max_commits=20, budget_seconds=5.0)

            self.assertEqual(res["source"], "自制")
            self.assertIn("预算", res["evidence"])
            self.assertLessEqual(api_calls, 2)

    def test_frontmatter_github_hint_prioritized_before_search_results(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-hint-") as td:
            skill_dir = self._make_skill(
                td, extra_fm="metadata:\n  source: https://github.com/example/cleanup-upstream\n"
            )
            local_sha = git_tree(skill_dir)
            queried: list[str] = []

            def fake_api(endpoint: str):
                queried.append(endpoint)
                if endpoint.startswith("repos/example/cleanup-upstream/commits?"):
                    return [{"sha": "abc123"}]
                if endpoint == "repos/example/cleanup-upstream/git/commits/abc123":
                    return {"tree": {"sha": local_sha}}
                raise AssertionError(f"should have matched frontmatter repo first, got {endpoint}")

            with mock.patch.object(
                github,
                "search_code",
                return_value=[{"repository": {"full_name": "other/noise"}, "path": "SKILL.md"}],
            ), mock.patch.object(github, "attribution", return_value={}), mock.patch.object(
                github, "api", side_effect=fake_api
            ):
                res = github.verify_source(skill_dir, "cleanup")

            self.assertEqual(res["source"], "https://github.com/example/cleanup-upstream")
            self.assertEqual(res["commit"], "abc123")
            self.assertTrue(queried[0].startswith("repos/example/cleanup-upstream/"))


if __name__ == "__main__":
    unittest.main()
