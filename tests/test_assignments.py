"""Assignment change detection, download safety, and error preservation. No browser or network."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import blackboard_batch_download as dl
import check_assignments as assignments
from course_session import load_config, load_course_meta


class _FakeResponse:
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None, url: str = ""):
        self._body = body
        self.status = status
        self.headers = headers or {}
        self.url = url

    async def body(self) -> bytes:
        return self._body


class AssignmentStatusTests(unittest.TestCase):
    def test_missing_previous_record_is_new(self):
        self.assertEqual(assignments.assignment_status(None, "2026-12-27", 10, "brief", []), "new")

    def test_same_due_points_text_and_files_are_unchanged(self):
        previous = {
            "due": "2026-12-27T15:59:00.000Z",
            "points": 10,
            "instructions_text": "Submit the report.",
            "files": {"https://learn.test/brief.pdf": {"sha256": "abc"}},
        }
        files = [{"source_key": "https://learn.test/brief.pdf", "sha256": "abc"}]
        self.assertEqual(
            assignments.assignment_status(previous, previous["due"], 10, "Submit the report.", files),
            "unchanged",
        )

    def test_replaced_file_or_due_date_is_changed(self):
        previous = {
            "due": "2026-12-27T15:59:00.000Z",
            "points": 10,
            "instructions_text": "Submit the report.",
            "files": {"https://learn.test/brief.pdf": {"sha256": "abc"}},
        }
        replaced = [{"source_key": "https://learn.test/brief.pdf", "sha256": "def"}]
        self.assertEqual(
            assignments.assignment_status(previous, previous["due"], 10, previous["instructions_text"], replaced),
            "changed",
        )
        self.assertEqual(
            assignments.assignment_status(previous, "2026-12-28T15:59:00.000Z", 10, previous["instructions_text"], [
                {"source_key": "https://learn.test/brief.pdf", "sha256": "abc"}
            ]),
            "changed",
        )

    def test_instructions_sha256_detects_edits_past_excerpt_limit(self):
        excerpt = "A" * 4000
        old_sha = hashlib.sha256((excerpt + " old rubric").encode()).hexdigest()
        new_sha = hashlib.sha256((excerpt + " new rubric").encode()).hexdigest()
        previous = {
            "due": "2026-12-27T15:59:00.000Z",
            "points": 10,
            "instructions_text": excerpt,
            "instructions_sha256": old_sha,
            "files": {},
        }
        self.assertEqual(
            assignments.assignment_status(previous, previous["due"], 10, excerpt, [], instructions_sha256=new_sha),
            "changed",
        )
        self.assertEqual(
            assignments.assignment_status(previous, previous["due"], 10, excerpt, [], instructions_sha256=old_sha),
            "unchanged",
        )

    def test_manifests_follow_config_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for code in ("CS101", "CS999"):
                folder = root / "courses" / f"{code} Example"
                folder.mkdir(parents=True)
                (folder / "blackboard-manifest.json").write_text(json.dumps({
                    "course": f"{code} Example",
                    "course_id": code,
                    "course_url": "https://learn.example/ultra/courses/" + code,
                }), encoding="utf-8")
            config_path = root / "config.json"
            config_path.write_text(json.dumps({
                "host": "https://learn.example",
                "output_root": "courses",
                "profile_dir": "profile",
                "course_codes": ["CS101"],
            }), encoding="utf-8")
            selected = load_config(config_path)
            metas = load_course_meta(include_folder=True, config=selected)
            self.assertEqual([item["code"] for item in metas], ["CS101"])
            self.assertTrue(metas[0]["folder"].is_dir())
            selected["course_codes"] = []
            self.assertEqual(
                {item["code"] for item in load_course_meta(include_folder=True, config=selected)},
                {"CS101", "CS999"},
            )

    def test_download_brief_resolves_relative_url_infers_extension_and_avoids_collisions(self):
        dl.set_host("https://learn.test")
        seen_urls: list[str] = []

        async def fake_get(url, headers=None, timeout=None):
            seen_urls.append(url)
            if url.endswith("file-1"):
                return _FakeResponse(b"%PDF-1.7 first", 200, {"content-type": "application/pdf"}, url)
            return _FakeResponse(b"%PDF-1.7 second", 200, {"content-type": "application/pdf"}, url)

        context = SimpleNamespace(request=SimpleNamespace(get=fake_get))
        with tempfile.TemporaryDirectory() as tmp:
            course_root = Path(tmp)
            used_names: dict[str, str] = {}
            first = asyncio.run(assignments.download_brief(
                context, course_root, "Assignment 1",
                {"label": "Brief", "href": "/bbcswebdav/file-1", "resource_url": "/bbcswebdav/file-1"},
                timeout_ms=15000, used_names=used_names,
            ))
            second = asyncio.run(assignments.download_brief(
                context, course_root, "Assignment 1",
                {"label": "Brief", "href": "/bbcswebdav/file-2", "resource_url": "/bbcswebdav/file-2"},
                timeout_ms=15000, used_names=used_names,
            ))
            self.assertEqual(seen_urls, ["https://learn.test/bbcswebdav/file-1", "https://learn.test/bbcswebdav/file-2"])
            self.assertEqual(first["label"], "Brief.pdf")
            self.assertTrue(second["label"].startswith("Brief__") and second["label"].endswith(".pdf"))
            self.assertNotEqual(first["relative_path"], second["relative_path"])
            self.assertEqual((course_root / first["relative_path"]).read_bytes(), b"%PDF-1.7 first")
            self.assertEqual((course_root / second["relative_path"]).read_bytes(), b"%PDF-1.7 second")
            self.assertFalse((course_root / "Assignments" / "Assignment 1" / "Archive").exists())

    def test_fetch_course_disambiguates_duplicate_titles_and_preserves_stale_file_on_partial_error(self):
        dl.set_host("https://learn.test")
        with tempfile.TemporaryDirectory() as tmp:
            course_root = Path(tmp)
            existing_pdf = course_root / "Assignments" / "Quiz 1" / "Guide.pdf"
            existing_pdf.parent.mkdir(parents=True)
            existing_pdf.write_bytes(b"%PDF-1.7 existing")
            existing_sha = dl.file_sha256(existing_pdf)

            records = [
                {
                    "title": "Quiz 1",
                    "content_id": "_10_1",
                    "path": ["Week 1", "Quiz 1"],
                    "handler": "resource/x-bb-assignment",
                    "due": "2026-06-01",
                    "points": 5,
                    "instructions_text": "First",
                    "instructions_sha256": hashlib.sha256(b"First").hexdigest(),
                    "files": [{"label": "Guide.pdf", "href": "https://learn.test/a.pdf", "source_key": "https://learn.test/a.pdf"}],
                },
                {
                    "title": "Quiz 1",
                    "content_id": "_20_1",
                    "path": ["Week 2", "Quiz 1"],
                    "handler": "resource/x-bb-assignment",
                    "due": "2026-06-08",
                    "points": 5,
                    "instructions_text": "Second",
                    "instructions_sha256": hashlib.sha256(b"Second").hexdigest(),
                    "files": [{"label": "Guide.pdf", "href": "https://learn.test/b.pdf", "source_key": "https://learn.test/b.pdf"}],
                },
            ]

            async def fake_get(url, headers=None, timeout=None):
                if url.endswith("a.pdf"):
                    return _FakeResponse(b"server error", 500, {}, url)
                return _FakeResponse(b"%PDF-1.7 second", 200, {"content-type": "application/pdf"}, url)

            context = SimpleNamespace(request=SimpleNamespace(get=fake_get))
            previous = {
                ("_course", "_10_1"): {
                    "due": "2026-06-01",
                    "points": 5,
                    "instructions_text": "First",
                    "files": {
                        "https://learn.test/a.pdf": {
                            "label": "Guide.pdf",
                            "source_key": "https://learn.test/a.pdf",
                            "relative_path": "Assignments/Quiz 1/Guide.pdf",
                            "sha256": existing_sha,
                        }
                    },
                }
            }
            meta = {"code": "CS101", "course": "CS101 Example", "course_id": "_course", "folder": course_root}
            with patch.object(dl, "collect_assignments", new=AsyncMock(return_value=records)):
                with patch.object(assignments, "now_sgt", return_value="2026-06-01T12:00:00+08:00"):
                    report = asyncio.run(assignments.fetch_course(context, meta, previous, timeout_ms=5000, max_depth=4))

            first, second = report["assignments"]
            self.assertEqual(first["folder"], "Quiz 1")
            self.assertEqual(second["folder"], "Quiz 1___20_1")
            self.assertEqual(first["status"], "partial")
            self.assertEqual(len(first["file_errors"]), 1)
            self.assertEqual(first["files"][0]["status"], "stale_error")
            self.assertEqual(first["files"][0]["sha256"], existing_sha)
            self.assertEqual(second["status"], "new")
            self.assertTrue((course_root / "Assignments" / "Quiz 1___20_1" / "Guide.pdf").is_file())

    def test_course_fetch_failure_preserves_previous_manifest_and_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            course_dir = root / "courses" / "CS101 Example"
            manifest_path = course_dir / "Assignments" / "assignment-manifest.json"
            manifest_path.parent.mkdir(parents=True)
            old_manifest = {
                "code": "CS101",
                "course": "CS101 Example",
                "course_id": "_c1",
                "count": 1,
                "assignments": [{"title": "HW 1", "content_id": "_a1", "status": "unchanged", "files": []}],
            }
            manifest_path.write_text(json.dumps(old_manifest), encoding="utf-8")
            out_file = root / "latest-assignments.json"
            diag_file = root / "diag" / "latest.json"
            out_file.write_text(json.dumps({"courses": [old_manifest]}), encoding="utf-8")
            fake_cfg = {
                "host": "https://learn.test",
                "output_root": root / "courses",
                "course_codes": ["CS101"],
                "request_timeout": 30,
                "crawl_depth": 4,
            }
            metas = [{"code": "CS101", "course": "CS101 Example", "course_id": "_c1", "folder": course_dir}]
            with patch.object(assignments, "OUT_FILE", out_file), \
                 patch.object(assignments, "DIAG_FILE", diag_file), \
                 patch.object(assignments, "get_config", return_value=fake_cfg), \
                 patch.object(assignments, "load_course_meta", return_value=metas), \
                 patch.object(assignments, "now_sgt", return_value="2026-06-02T12:00:00+08:00"), \
                 patch.object(assignments, "fetch_course", new=AsyncMock(side_effect=RuntimeError("HTTP 503"))):
                rc = asyncio.run(assignments.check_open_session(object()))

            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8")), old_manifest)
            saved = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(saved["courses"][0]["count"], 1)
            self.assertTrue(saved["courses"][0]["stale"])
            self.assertIn("HTTP 503", saved["courses"][0]["error"])

    def test_load_previous_handles_corrupt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "latest-assignments.json"
            bad.write_text("{not valid json", encoding="utf-8")
            with patch.object(assignments, "OUT_FILE", bad):
                self.assertEqual(assignments.load_previous(), {})


if __name__ == "__main__":
    unittest.main()
