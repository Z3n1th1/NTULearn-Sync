"""Config loading stays independent of any one machine or term."""
from __future__ import annotations

import importlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))

from course_session import course_selected, load_config


class ConfigTests(unittest.TestCase):
    def test_relative_paths_resolve_beside_the_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "config.json"
            path.write_text(json.dumps({
                "host": "https://learn.example/",
                "output_root": "courses",
                "profile_dir": "profile",
                "course_codes": "CS101",
                "settle_ms": 0,
                "crawl_depth": 0,
            }), encoding="utf-8")
            cfg = load_config(path)
            self.assertEqual(cfg["host"], "https://learn.example")
            self.assertEqual(cfg["output_root"], (root / "courses").resolve())
            self.assertEqual(cfg["profile_dir"], str((root / "profile").resolve()))
            self.assertEqual(cfg["course_codes"], ["CS101"])
            self.assertEqual(cfg["course_list"], "https://learn.example/ultra/course")
            self.assertEqual(cfg["settle_ms"], 0)
            self.assertEqual(cfg["crawl_depth"], 0)

    def test_missing_file_and_missing_folder_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "config.json"
            with self.assertRaises(FileNotFoundError):
                load_config(missing)
            missing.write_text('{"host": "https://learn.example"}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(missing)
            missing.write_text(json.dumps({
                "host": "https://learn.example",
                "output_root": "courses",
                "profile_dir": "profile",
                "request_timeout": 0,
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(missing)

    def test_course_selection_accepts_a_hyphenated_card_name(self):
        self.assertTrue(course_selected("CS101 Networks", ["CS101"]))
        self.assertTrue(course_selected("CS101-NETWORKS", ["cs101"]))
        self.assertFalse(course_selected("CS999 Other", ["CS101"]))
        self.assertTrue(course_selected("Anything", []))

    def test_importing_refresh_sources_has_no_side_effects(self):
        import blackboard_batch_download as bb
        before_fetch = bb.fetch_attachment
        before_discover = bb.discover_course_materials
        before_save = bb.save_manifest
        sys.modules.pop("refresh_sources", None)
        module = importlib.import_module("refresh_sources")
        self.assertTrue(callable(module.main))
        self.assertIs(bb.fetch_attachment, before_fetch)
        self.assertIs(bb.discover_course_materials, before_discover)
        self.assertIs(bb.save_manifest, before_save)

    def test_published_files_do_not_name_one_term_or_machine(self):
        banned_patterns = [
            re.compile(r"\bAY20\d\d\b", re.I),
            re.compile(r"\b[A-Z]{2}\d{4}\b"),
            re.compile(r"(?:^|[\s'\"(])[A-Za-z]:[/\\]"),
            re.compile(r"codex-runtimes", re.I),
            re.compile(r"\bpy3\d+\b", re.I),
        ]
        names = [
            "README.md",
            "README.zh-CN.md",
            "config.example.json",
            "course_session.py",
            "refresh_sources.py",
            "check_assignments.py",
            "check_announcements.py",
            "blackboard_batch_download.py",
            "source_registry.py",
            "bilingual_queue.py",
            "publish_bilingual.py",
            "build_exam_digest.py",
            "requirements.txt",
            "reader.css",
            "reader.js",
            "templates/reader.html",
        ]
        for name in names:
            text = (TOOLS / name).read_text(encoding="utf-8")
            for pattern in banned_patterns:
                match = pattern.search(text)
                self.assertIsNone(match, f"{name} matches machine/term pattern {pattern.pattern}: {match.group(0) if match else ''}")
        example = json.loads((TOOLS / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(example["course_codes"], [])
        self.assertTrue(example["host"].startswith("https://"))


if __name__ == "__main__":
    unittest.main()
