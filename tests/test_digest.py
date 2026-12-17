"""Tests for the unified Course Complete Digest builder (default all-content, optional legacy scope filter)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

import build_exam_digest as digest


SAMPLE_MD = """# CS101 Course Digest

<!-- scope: midterm -->
## Part I

### 1. Basics

📖 双语原页：[P1](../Bilingual/01_Slides.html#chapter-1-page-1)

中文**（重点）**和行内代码 `foo**（不改）**bar`。

> ⚠️ 易错陷阱：不要混淆 A 与 B。

<!-- scope: post-midterm -->
## Part II

### 2. Advanced

Post-midterm content.

<!-- scope: all -->
## Glossary

| Term | Meaning |
| --- | --- |
| LWE | Learning With Errors |
"""


class DigestBuilderTests(unittest.TestCase):
    def test_cjk_bold_normalization_preserves_inline_code(self):
        rendered = digest.render_markdown("中文**（重点）**和 `foo**（不改）**bar`。")
        self.assertIn("<strong>（重点）</strong>", rendered)
        self.assertIn("<code>foo**（不改）**bar</code>", rendered)
        self.assertNotIn("&#8203;", rendered)

    def test_build_html_applies_scopes_controls_and_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "Course_Complete_Digest.md"
            out = root / "Course_Complete_Digest.html"
            src.write_text(SAMPLE_MD, encoding="utf-8")
            res = digest.build_html(
                src,
                out,
                course="CS101 · Example",
                title="CS101 Digest",
                default_scope="midterm",
                enable_scope_filter=True,
            )
            self.assertEqual(res["scopes"], ["midterm", "post-midterm"])
            soup = BeautifulSoup(out.read_text(encoding="utf-8"), "html.parser")
            cfg = json.loads(soup.find("script", id="digest-config").string)
            self.assertEqual(cfg["defaultScope"], "midterm")
            self.assertEqual(cfg["scopes"], ["midterm", "post-midterm"])
            self.assertIsNotNone(soup.select_one("#toggle-sidebar"))
            self.assertIsNotNone(soup.select_one("#digest-search"))
            self.assertIsNotNone(soup.select_one("#fontSize"))
            self.assertEqual(len(soup.select(".scope-btn")), 3)
            self.assertIsNotNone(soup.select_one("blockquote.trap"))
            self.assertIsNotNone(soup.select_one("p.slide-ref"))
            self.assertEqual(soup.select_one("h3[data-scope='midterm']").get("data-scope"), "midterm")
            self.assertEqual(soup.select_one("h3[data-scope='post-midterm']").get("data-scope"), "post-midterm")

            # Default mode (enable_scope_filter=False) shows all slides cleanly without scope buttons
            out_all = root / "Course_All.html"
            res_all = digest.build_html(src, out_all, course="CS101 · Example", title="CS101 All")
            self.assertEqual(res_all["scopes"], [])
            soup_all = BeautifulSoup(out_all.read_text(encoding="utf-8"), "html.parser")
            self.assertEqual(len(soup_all.select(".scope-btn")), 0)
            self.assertEqual(len(soup_all.select(".scope-pill")), 0)
            all_html = out_all.read_text(encoding="utf-8")
            self.assertNotIn("只看期中范围", all_html)
            self.assertNotIn("支持范围切换", all_html)


if __name__ == "__main__":
    unittest.main()
