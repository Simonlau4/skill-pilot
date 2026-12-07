"""Offline tests ensuring verify_source respects candidate, commit, and wall-clock budgets."""
from __future__ import annotations

import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path, PureWindowsPath
from unittest import mock

from tests import set_up_home
from skill_pilot import operations, store, updates
from skill_pilot.sources import github, normalize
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

            self.assertEqual(res["source"], "来源不明")
            self.assertEqual(res["source_path"], "")
            self.assertEqual(res["confidence"], "低")
            self.assertIn("预算", res["evidence"])
            self.assertEqual(normalize(res)["skip_reason"], "unknown")
            self.assertEqual(len(seen_repos), 2)
            self.assertEqual(commit_calls, 6)

    def test_exact_max_commits_page_boundary_marks_budget_exhausted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-boundary-") as td:
            skill_dir = self._make_skill(td)
            fake_items = [{"repository": {"full_name": "org/exact-20"}, "path": "SKILL.md"}]

            def make_api(count: int):
                def fake_api(endpoint: str):
                    if "/commits?" in endpoint:
                        return [{"sha": f"sha-{j}"} for j in range(count)]
                    if "/git/commits/" in endpoint:
                        return {"tree": {"sha": "non-matching"}}
                    raise AssertionError(f"unexpected endpoint {endpoint}")
                return fake_api

            # Exact full page (20 commits when max_commits=20): more commits may exist -> budget exhausted.
            with mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=make_api(20)):
                exhausted = github.verify_source(
                    skill_dir, "cleanup", max_candidates=5, max_commits=20, budget_seconds=60.0
                )

            self.assertEqual(exhausted["source"], "来源不明")
            self.assertEqual(exhausted["source_path"], "")
            self.assertEqual(exhausted["confidence"], "低")
            self.assertIn("上限", exhausted["evidence"])
            self.assertEqual(normalize(exhausted)["skip_reason"], "unknown")

            # Short page (19 commits when max_commits=20): history genuinely ended -> self-made.
            with mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=make_api(19)):
                conclusive = github.verify_source(
                    skill_dir, "cleanup", max_candidates=5, max_commits=20, budget_seconds=60.0
                )

            self.assertEqual(conclusive["source"], "自制")
            self.assertEqual(conclusive["source_path"], "本机维护")
            self.assertEqual(conclusive["confidence"], "高")
            self.assertEqual(normalize(conclusive)["skip_reason"], "self_made")

    def test_commit_cap_on_earlier_candidate_does_not_truncate_later_candidate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-multi-") as td:
            skill_dir = self._make_skill(td)
            local_sha = git_tree(skill_dir)
            fake_items = [
                {"repository": {"full_name": "org/busy-first"}, "path": "SKILL.md"},
                {"repository": {"full_name": "org/match-second"}, "path": "SKILL.md"},
            ]
            seen_pages: list[tuple[str, int]] = []

            def fake_api(endpoint: str):
                if "/commits?" in endpoint:
                    repo, qs = endpoint.split("/commits?", 1)
                    repo = repo.removeprefix("repos/")
                    params = urllib.parse.parse_qs(qs)
                    page = int(params["page"][0])
                    per_page = int(params["per_page"][0])
                    seen_pages.append((repo, page))
                    if repo == "org/busy-first":
                        return [{"sha": f"busy-p{page}-{j}"} for j in range(per_page)]
                    if repo == "org/match-second":
                        if page == 1:
                            return [{"sha": f"match-p1-{j}"} for j in range(per_page)]
                        return [{"sha": "match-p2-0"}, {"sha": "match-p2-hit"}]
                if "/git/commits/" in endpoint:
                    sha = endpoint.rsplit("/", 1)[-1]
                    return {"tree": {"sha": local_sha if sha == "match-p2-hit" else "different-tree"}}
                raise AssertionError(f"unexpected endpoint {endpoint}")

            with mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=fake_api):
                res = github.verify_source(
                    skill_dir, "cleanup", max_candidates=3, max_commits=150, budget_seconds=60.0
                )

            self.assertEqual(res["source"], "https://github.com/org/match-second")
            self.assertEqual(res["commit"], "match-p2-hit")
            self.assertEqual(res["confidence"], "高")
            self.assertIn(("org/match-second", 2), seen_pages)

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

            self.assertEqual(res["source"], "来源不明")
            self.assertEqual(res["confidence"], "低")
            self.assertEqual(normalize(res)["skip_reason"], "unknown")
            self.assertIn("预算", res["evidence"])
            self.assertLessEqual(api_calls, 2)

    def test_frontmatter_github_hint_prioritized_and_strips_punctuation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-hint-") as td:
            skill_dir = self._make_skill(
                td, extra_fm="metadata:\n  note: see https://github.com/example/cleanup-upstream.\n"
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

    def test_frontmatter_hint_reorders_existing_subdir_candidate_without_synthetic_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-sub-") as td:
            skill_dir = self._make_skill(
                td, extra_fm="metadata:\n  source: https://github.com/example/monorepo.\n"
            )
            local_sha = git_tree(skill_dir)
            queried: list[str] = []

            def fake_api(endpoint: str):
                queried.append(endpoint)
                if endpoint.startswith("repos/example/monorepo/commits?"):
                    self.assertIn("skills%2Fcleanup%2FSKILL.md", endpoint)
                    return [{"sha": "sub123"}]
                if endpoint == "repos/example/monorepo/git/commits/sub123":
                    return {"tree": {"sha": "root-tree"}}
                if endpoint == "repos/example/monorepo/git/trees/root-tree":
                    return {"tree": [{"path": "skills", "type": "tree", "sha": "skills-tree"}]}
                if endpoint == "repos/example/monorepo/git/trees/skills-tree":
                    return {"tree": [{"path": "cleanup", "type": "tree", "sha": local_sha}]}
                raise AssertionError(f"unexpected endpoint {endpoint}")

            search_hits = [
                {"repository": {"full_name": "other/noise"}, "path": "skills/cleanup/SKILL.md"},
                {"repository": {"full_name": "example/monorepo"}, "path": "skills/cleanup/SKILL.md"},
            ]
            with mock.patch.object(github, "search_code", return_value=search_hits), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=fake_api):
                res = github.verify_source(skill_dir, "cleanup", max_candidates=1)

            self.assertEqual(res["source"], "https://github.com/example/monorepo")
            self.assertEqual(res["source_path"], "skills/cleanup")
            self.assertEqual(res["commit"], "sub123")
            self.assertEqual(len([q for q in queried if "/commits?" in q]), 1)

    def test_verify_source_uses_posix_paths_under_windows_path_semantics(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sp-verify-posix-") as td:
            skill_dir = self._make_skill(td)
            local_sha = git_tree(skill_dir)
            queried: list[str] = []
            real_path = Path

            def windows_path_for_remote(raw):
                if isinstance(raw, real_path) or str(raw) == str(skill_dir):
                    return real_path(raw)
                return PureWindowsPath(raw)

            def fake_api(endpoint: str):
                queried.append(endpoint)
                self.assertNotIn("\\", endpoint)
                self.assertNotIn("%5C", endpoint.upper())
                if endpoint.startswith("repos/example/hinted/commits?"):
                    self.assertIn("path=nested%2Fcleanup%2FSKILL.md", endpoint)
                    return []
                if endpoint.startswith("repos/example/monorepo/commits?"):
                    self.assertIn("path=a%2Fb%2Fcleanup%2FSKILL.md", endpoint)
                    return [{"sha": "win123"}]
                if endpoint == "repos/example/monorepo/git/commits/win123":
                    return {"tree": {"sha": "root-tree"}}
                if endpoint == "repos/example/monorepo/git/trees/root-tree":
                    return {"tree": [{"path": "a", "type": "tree", "sha": "a-tree"}]}
                if endpoint == "repos/example/monorepo/git/trees/a-tree":
                    return {"tree": [{"path": "b", "type": "tree", "sha": "b-tree"}]}
                if endpoint == "repos/example/monorepo/git/trees/b-tree":
                    return {"tree": [{"path": "cleanup", "type": "tree", "sha": local_sha}]}
                raise AssertionError(f"unexpected endpoint {endpoint}")

            search_hits = [
                {"repository": {"full_name": "other/noise"}, "path": "x/y/other/SKILL.md"},
                {"repository": {"full_name": "example/monorepo"}, "path": "a/b/cleanup/SKILL.md"},
            ]
            hint_map = {
                "cleanup": {
                    "source": "https://github.com/example/hinted",
                    "source_path": "nested\\cleanup",
                }
            }
            with mock.patch.object(github, "Path", side_effect=windows_path_for_remote), \
                 mock.patch.object(github, "search_code", return_value=search_hits), \
                 mock.patch.object(github, "attribution", return_value=hint_map), \
                 mock.patch.object(github, "api", side_effect=fake_api):
                res = github.verify_source(skill_dir, "cleanup")

            self.assertEqual(res["source"], "https://github.com/example/monorepo")
            self.assertEqual(res["source_path"], "a/b/cleanup")
            self.assertNotIn("\\", res["source_path"])
            self.assertEqual(res["commit"], "win123")
            self.assertTrue(any("repos/example/hinted/commits?" in q for q in queried))

    def test_absorb_with_budget_exhausted_does_not_mark_self_made(self) -> None:
        with tempfile.TemporaryDirectory(prefix="skill pilot budget home ") as td:
            set_up_home(self, Path(td))
            seed = self.home / ".codex" / "skills" / "existing"
            seed.mkdir(parents=True, exist_ok=True)
            (seed / "SKILL.md").write_text("---\nname: existing\ndescription: seed\n---\nbody\n", encoding="utf-8")
            plan = store.preview(self.home)
            store.apply(plan["plan_id"], self.home)

            incoming = self.home / ".codex" / "skills" / "cleanup"
            incoming.mkdir(parents=True, exist_ok=True)
            (incoming / "SKILL.md").write_text("---\nname: cleanup\ndescription: demo\n---\nbody\n", encoding="utf-8")

            fake_items = [{"repository": {"full_name": "org/exact-20"}, "path": "SKILL.md"}]

            def fake_api(endpoint: str):
                if "/commits?" in endpoint:
                    return [{"sha": f"sha-{j}"} for j in range(github.VERIFY_SOURCE_MAX_COMMITS_PER_CANDIDATE)]
                if "/git/commits/" in endpoint:
                    return {"tree": {"sha": "non-matching"}}
                raise AssertionError(f"unexpected endpoint {endpoint}")

            with mock.patch.object(operations, "curated_dependencies", return_value=({}, {})), \
                 mock.patch.object(github, "search_code", return_value=fake_items), \
                 mock.patch.object(github, "attribution", return_value={}), \
                 mock.patch.object(github, "api", side_effect=fake_api):
                operations.absorb(all_skills=True, home=self.home)

            registry = json.loads((self.home / ".skill-pilot" / "registry.json").read_text(encoding="utf-8"))
            saved_source = registry["skills"]["cleanup"]["source"]
            self.assertEqual(saved_source["source"], "来源不明")
            self.assertEqual(saved_source["confidence"], "低")
            self.assertEqual(normalize(saved_source)["skip_reason"], "unknown")
            self.assertNotEqual(normalize(saved_source)["skip_reason"], "self_made")

            review = updates.create(self.home)
            unchecked_by_code = {item["code"]: item["names"] for item in review["unchecked"]}
            self.assertIn("cleanup", unchecked_by_code.get("unknown", []))
            self.assertNotIn("cleanup", unchecked_by_code.get("self_made", []))


if __name__ == "__main__":
    unittest.main()
