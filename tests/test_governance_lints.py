"""Executable governance lints replacing mechanically checkable prose from AGENTS.md, DESIGN.md, and PRODUCT.md."""
from __future__ import annotations

import ast
import html
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = ROOT / "skill_pilot"
STATIC_DIR = PKG_DIR / "web" / "static"

# Generic personal-home detector (avoids embedding any maintainer username in public repo tests).
PERSONAL_HOME_RE = re.compile(r"(?:(?:/Users/|/home/)|[A-Za-z]:[\\/]+Users[\\/]+)([A-Za-z0-9._-]+)")
PLACEHOLDER_USERS = frozenset(
    {
        "admin",
        "alice",
        "app",
        "bob",
        "demo",
        "dev",
        "example",
        "foo",
        "me",
        "node",
        "runner",
        "root",
        "secret",
        "someone",
        "test",
        "tester",
        "ubuntu",
        "user",
        "username",
        "yourname",
    }
)

BANNED_UI_JARGON = (
    r"\bsymlink\b",
    r"\bTOML\b",
    r"\bhash\b",
    r"\bdiff\b",
    r"\bgit\b",
)

EMOJI_ICON_RE = re.compile(
    "["
    "\U0001F300-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F900-\U0001F9FF"
    "\U00002600-\U000027BF"
    "]"
)

REQUIRED_CSS_TOKENS = (
    "--ground",
    "--panel",
    "--panel-soft",
    "--panel-deep",
    "--line",
    "--line-strong",
    "--ink",
    "--ink-2",
    "--muted",
    "--shell",
    "--shell-2",
    "--shell-ink",
    "--pending",
    "--danger-ink",
    "--radius-sm",
    "--radius-lg",
    "--fs-tiny",
    "--fs-small",
    "--fs-body",
    "--fs-section",
    "--fs-title",
)

UI_ATTR_RE = re.compile(r"""\b(?:aria-label|title|placeholder)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)


class SkillPilotGovernanceLintTests(unittest.TestCase):
    def test_python_stdlib_only_in_package(self) -> None:
        """AGENTS.md: Python 3.11+ standard library only; no third-party runtime imports."""
        third_party: list[str] = []
        for py_file in sorted(PKG_DIR.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        if top not in sys.stdlib_module_names and top != "skill_pilot":
                            third_party.append(f"{py_file.relative_to(ROOT)} -> {top}")
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".")[0]
                    if top not in sys.stdlib_module_names and top != "skill_pilot":
                        third_party.append(f"{py_file.relative_to(ROOT)} -> {top}")
        self.assertEqual(third_party, [], "skill_pilot must use Python standard library only")

    def test_no_hardcoded_personal_paths_in_code_or_tests(self) -> None:
        """AGENTS.md: Generic & reproducible; never embed maintainer home paths or usernames."""
        hits: list[str] = []
        for folder in (PKG_DIR, ROOT / "tests", ROOT / "scripts"):
            if not folder.exists():
                continue
            for path in sorted(folder.rglob("*")):
                if not path.is_file() or path.suffix not in {".py", ".js", ".css", ".html", ".json", ".sh", ".md"}:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for m in PERSONAL_HOME_RE.finditer(text):
                    user = m.group(1).lower()
                    if user not in PLACEHOLDER_USERS:
                        hits.append(f"{path.relative_to(ROOT)}: {m.group(0)}")
        self.assertEqual(hits, [], f"Personal home paths found: {hits}")

    def test_no_banned_jargon_or_emojis_in_ui_html(self) -> None:
        """AGENTS.md & DESIGN.md: Plain Chinese copy without symlink/TOML/hash/diff/git jargon or emoji icons."""
        raw = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        no_comments = re.sub(r"<!--.*?-->", "", raw, flags=re.S)
        no_code_blocks = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", no_comments, flags=re.S | re.I)
        attr_texts = [m.group(1) if m.group(1) is not None else m.group(2) for m in UI_ATTR_RE.finditer(no_code_blocks)]
        visible_body = re.sub(r"<[^>]+>", " ", no_code_blocks)
        ui_text = html.unescape(visible_body + "\n" + "\n".join(attr_texts))

        jargon_hits: list[str] = []
        for pat in BANNED_UI_JARGON:
            for m in re.finditer(pat, ui_text, flags=re.IGNORECASE):
                jargon_hits.append(m.group(0))
        self.assertEqual(jargon_hits, [], f"User-facing UI HTML must not expose developer jargon: {jargon_hits}")

        emoji_hits = EMOJI_ICON_RE.findall(ui_text)
        self.assertEqual(emoji_hits, [], f"Use SVG symbols instead of emoji icons: {emoji_hits}")

        self.assertNotIn("助手", ui_text)

    def test_user_copy_uses_agent(self) -> None:
        for name in ("app.js", "diagnostics.js"):
            self.assertNotIn("助手", (STATIC_DIR / name).read_text(encoding="utf-8"), name)
        for path in PKG_DIR.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn("助手", node.value, f"{path}:{node.lineno}")

    def test_css_design_tokens_and_tabular_nums(self) -> None:
        """DESIGN.md: Core semantic CSS variables and tabular-nums must remain defined in app.css."""
        raw_css = (STATIC_DIR / "app.css").read_text(encoding="utf-8")
        css = re.sub(r"/\*.*?\*/", "", raw_css, flags=re.S)
        missing = [tok for tok in REQUIRED_CSS_TOKENS if f"{tok}:" not in css]
        self.assertEqual(missing, [], f"Missing required :root tokens in app.css: {missing}")
        self.assertIn("tabular-nums", css, "Numeric values must keep tabular-nums enabled in app.css")

    def test_frontend_app_js_syntax_clean(self) -> None:
        """AGENTS.md: Frontend JS must pass `node --check` without syntax errors."""
        for js_name in ("app.js", "diagnostics.js"):
            js_path = STATIC_DIR / js_name
            if not js_path.exists():
                continue
            proc = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"node --check failed on {js_name}: {proc.stderr}")

    def test_tests_init_enforces_temp_home_guard(self) -> None:
        """AGENTS.md: Test helper must reject real home paths and allow only temp subdirs."""
        import tests as test_pkg

        with self.assertRaises(AssertionError):
            test_pkg.set_up_home(self, Path.home())
        with tempfile.TemporaryDirectory(prefix="sp-guard-ok-") as td:
            sub = Path(td) / "space home"
            sub.mkdir()
            test_pkg.set_up_home(self, sub)
            self.assertEqual(self.home, sub.resolve())

    def test_manual_only_skills_excluded_from_automatic_session_visibility(self) -> None:
        """Ablation recurring failure mode (5/9 runs): manual-only skills must not count as automatic context load."""
        from skill_pilot import scan

        with tempfile.TemporaryDirectory(prefix="sp-gov-vis-") as td:
            home = Path(td) / "space home"
            codex_skills = home / ".codex" / "skills"
            for name, extra in (("auto-one", ""), ("manual-one", "disable-model-invocation: true\n")):
                d = codex_skills / name
                d.mkdir(parents=True, exist_ok=True)
                (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: demo text\n{extra}---\n", encoding="utf-8")
            inv = scan.scan(home)
            codex = next((a for a in inv.get("agents", []) if a.get("id") == "codex"), None)
            self.assertIsNotNone(codex)
            self.assertEqual(codex["visible_skill_count"], 1, "manual-only skill must be excluded from automatic session count")

    def test_root_agent_docs_stay_concise(self) -> None:
        """Prevent prose bloat from creeping back into AGENTS.md and DESIGN.md after ablation pruning."""
        agents_b = (ROOT / "AGENTS.md").stat().st_size
        design_b = (ROOT / "DESIGN.md").stat().st_size
        self.assertLessEqual(agents_b, 2800, f"AGENTS.md is {agents_b} bytes (cap 2800)")
        self.assertLessEqual(design_b, 2000, f"DESIGN.md is {design_b} bytes (cap 2000)")


if __name__ == "__main__":
    unittest.main()
