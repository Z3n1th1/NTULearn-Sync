"""Check physical and per-page bilingual coverage with small synthetic publications."""
import io
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PIL import Image

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import bilingual_queue as queue


class QueueCoverageTests(unittest.TestCase):
    def setUp(self):
        self.book = TOOLS / "fixture" / "Example_Bilingual_Notes.ipynb"
        self.reader = self.book.with_name("Example_Bilingual_Reader.html")
        self.pdf = self.book.with_name("lesson.pdf")
        self.hash = "a" * 64
        self.links = {"guide": {self.reader: {""}}, "dashboard": {self.reader: {"chapter-1-page-1"}}}
        self.pairs = [{"pair_id": f"stable-{i}", "pdf_page_1based": i, "image": f"{i}.png",
                       "source_sha256": self.hash} for i in (1, 2)]
        self.cells = [{"cell_type": "markdown", "id": "intro", "metadata": {}, "source": "介绍"}]
        self.articles = []
        for i, pair in enumerate(self.pairs, 1):
            for role, text in (("original_image", f"![原页]({i}.png)"), ("translation", f"### 标题\n\n第{i}页正文")):
                self.cells.append({"cell_type": "markdown", "id": f"cell-{i}-{role}",
                                   "metadata": {"courseware": {**pair, "role": role}}, "source": text})
            self.articles.append(
                f'<article class="page-card" id="chapter-1-page-{i}" data-page="{i}">'
                f'<div class="page-head"><a href="lesson.pdf#page={i}">PDF</a></div>'
                f'<div class="original"><img src="{i}.png"></div>'
                f'<div class="translation"><h3>标题</h3><p>第{i}页正文</p></div></article>'
            )
        self.data = {"nbformat_minor": 5, "cells": self.cells, "metadata": {"courseware_pairs": self.pairs}}
        png = io.BytesIO()
        Image.new("RGB", (4, 4), "white").save(png, "PNG")
        open_image = Image.open
        self.images = {f"{i}.png": png.getvalue() for i in (1, 2)}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(Path, "is_file", return_value=True))
        self.stack.enter_context(patch.object(Path, "read_text", side_effect=lambda **_: self.html()))
        self.stack.enter_context(patch.object(Image, "open", side_effect=lambda p: open_image(io.BytesIO(self.images[p.name]))))

    def html(self):
        return f'<div class="source-note">{self.hash}</div>' + ''.join(self.articles)

    def validate(self):
        return queue.verify_publication(self.book, self.data, self.pdf, self.hash, 2, self.links)

    def test_valid_pairs_and_extra_user_cell(self):
        self.cells.insert(2, {"id": "my-note", "metadata": {}, "cell_type": "markdown", "source": "复习笔记"})
        self.assertEqual(self.validate()[1], set())

    def test_coordinated_truncation_against_physical_pdf(self):
        self.pairs.pop()
        self.data["cells"] = self.cells[:3]
        self.articles.pop()
        self.assertEqual(self.validate()[1], {"physical_page_count_mismatch"})

    def test_reader_swapped_text_image_anchor_and_pdf_page(self):
        self.articles[0] = self.articles[0].replace('src="1.png"', 'src="2.png"').replace("第1页正文", "第2页正文")
        self.articles[0] = self.articles[0].replace("chapter-1-page-1", "chapter-1-page-2").replace("#page=1", "#page=2")
        fields, issues = self.validate()
        self.assertTrue({"reader_translation_mismatch", "reader_original_image_mismatch", "reader_page_id_mismatch",
                         "reader_pdf_page_link_mismatch", "dashboard_not_linked"} <= issues)
        self.assertEqual(fields["issue_pages"]["reader_translation_mismatch"], [1])

    def test_invalid_pair_and_cell_roles(self):
        self.pairs[1]["pdf_page_1based"] = 1
        self.cells[2]["metadata"]["courseware"]["role"] = "original_image"
        self.cells[2]["id"] = self.cells[1]["id"]
        self.assertTrue({"duplicate_notebook_role", "invalid_or_duplicate_cell_id", "incomplete_notebook_cells",
                         "noncontinuous_page_pairs", "notebook_pair_mismatch"} <= self.validate()[1])
        self.pairs[1]["pair_id"] = self.pairs[0]["pair_id"]
        self.assertIn("invalid_pair_id", self.validate()[1])

    def test_blank_translation_and_broken_image(self):
        self.cells[2]["source"] = "### 标题"
        self.articles[0] = self.articles[0].replace("<p>第1页正文</p>", "")
        self.images["2.png"] = b"truncated"
        fields, issues = self.validate()
        self.assertEqual(issues, {"empty_translation", "unreadable_page_image"})
        self.assertEqual(fields["issue_pages"]["unreadable_page_image"], [2])
        self.cells[2]["source"] += "\n\n待翻译"
        self.articles[0] = self.articles[0].replace("</h3>", "</h3><p>待翻译</p>")
        self.assertIn("empty_translation", self.validate()[1])

    def test_declared_excerpt_remains_pending(self):
        self.data["metadata"]["excerpted_pages"] = [2]
        self.articles[1] = self.articles[1].replace('<a href="lesson.pdf#page=2">PDF</a>', '')
        fields, issues = self.validate()
        self.assertEqual(issues, {"defensive_excerpt_only"})
        self.assertEqual(fields["excerpted_pages"], [2])
