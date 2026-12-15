"""Pure-function tests for Blackboard course discovery and incremental manifests."""

from pathlib import Path
import asyncio
import json
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blackboard_batch_download as bb


class BlackboardDownloadTests(unittest.TestCase):
    def test_url_identity_drops_signed_parameters_but_keeps_content_id(self):
        first = "https://learn.test/file.pdf?content_id=42&ks=secret&expires=10"
        second = "https://learn.test/file.pdf?expires=99&content_id=42&ks=other"
        self.assertEqual(bb.normalise_url(first), bb.normalise_url(second))

    def test_content_file_metadata_is_extracted_from_blackboard_document_body(self):
        body = {
            "rawText": '<a data-bbfile="{&quot;displayName&quot;:&quot;Lecture01.pdf&quot;,&quot;resourceUrl&quot;:&quot;https://learn.test/bbcswebdav/file.pdf&quot;,&quot;mimeType&quot;:&quot;application/pdf&quot;}"></a>'
        }
        files = bb.content_files_from_body(body)
        self.assertEqual(files, [{
            "href": "https://learn.test/bbcswebdav/file.pdf",
            "label": "Lecture01.pdf",
            "download": "true",
            "resource_url": "https://learn.test/bbcswebdav/file.pdf",
            "viewer_url": "",
        }])

    def test_bbfile_with_a_raw_quote_still_extracts_every_attachment(self):
        raw = (
            '<a data-bbfile="{&quot;displayName&quot;:&quot;Lab-Brief.pdf&quot;,'
            '&quot;resourceUrl&quot;:&quot;https://learn.test/bbcswebdav/xid-2_1&quot;,'
            '&quot;viewerUrl&quot;:&quot;https://learn.test/bbcswebdav/xid-2_1"}"></a>'
            '<a data-bbfile="{&quot;fileName&quot;:&quot;Lab-Files.zip&quot;,'
            '&quot;resourceUrl&quot;:&quot;https://learn.test/bbcswebdav/xid-3_1"}"></a>'
        )
        files = bb.content_files_from_body({"rawText": raw})
        self.assertEqual([item["label"] for item in files], ["Lab-Brief.pdf", "Lab-Files.zip"])
        self.assertEqual(files[0]["href"], "https://learn.test/bbcswebdav/xid-2_1")

    def test_assignment_record_reads_brief_and_ignores_attempt_state(self):
        item = {
            "id": "_900_1",
            "title": "Assignment 1",
            "contentHandler": "resource/x-bb-asmt-test-link",
            "modifiedDate": 10,
            "genericReadOnlyData": {"dueDate": "2026-06-01T15:59:00.000Z"},
            "contentDetail": {"resource/x-bb-asmt-test-link": {"test": {
                "deploymentSettings": {"attemptCount": -1, "restrictLocation": {"userIpAddress": "hidden"}},
                "gradingColumn": {"possible": 10.0},
                "assessment": {"instructions": {"rawText": (
                    '<a data-bbfile="{&quot;displayName&quot;:&quot;Brief.pdf&quot;,'
                    '&quot;resourceUrl&quot;:&quot;https://learn.test/brief.pdf"}"></a>'
                )}},
            }}},
        }
        record = bb.assessment_record_from_item(item)
        self.assertEqual(record["title"], "Assignment 1")
        self.assertEqual(record["points"], 10.0)
        self.assertTrue(record["unlimited_attempts"])
        self.assertEqual(record["files"][0]["label"], "Brief.pdf")
        self.assertNotIn("hidden", json.dumps(record))

    def test_assignment_files_are_not_classified_as_tutorials(self):
        self.assertEqual(bb.material_category_dir("Lab-Brief.pdf", "Assignment 1"), "Assignments")
        self.assertEqual(bb.material_category_dir("Assignment-Brief.pdf", ""), "Assignments")
        self.assertEqual(bb.material_category_dir("Tutorial01.pdf", "Tutorials"), "Tutorials")
        self.assertEqual(bb.material_category_dir("Lecture01.pdf", "Lecture Notes"), "Lectures")

    def test_direct_course_file_item_is_included_in_original_course_order(self):
        item = {
            "id": "_200_1",
            "courseId": "_100_1",
            "title": "Part-I-Slides.pdf",
            "contentHandler": "resource/x-bb-file",
            "modifiedDate": 123456,
            "contentDetail": {"resource/x-bb-file": {"file": {
                "fileName": "Part-I-Slides.pdf",
                "permanentUrl": "/bbcswebdav/permanent.pdf",
                "viewerUrl": "/bbcswebdav/viewer.pdf?render=inline",
            }}},
        }
        result = bb.content_file_from_item(item, "https://learn.test/ultra/courses/course-1/outline", "Course Content")
        self.assertEqual(result["href"], "https://learn.test/bbcswebdav/permanent.pdf")
        self.assertEqual(result["resource_url"], "https://learn.test/bbcswebdav/permanent.pdf")
        self.assertEqual(result["viewer_url"], "https://learn.test/bbcswebdav/viewer.pdf?render=inline")
        self.assertEqual(result["source_key"], "blackboard-content://_100_1/_200_1")
        self.assertEqual(result["source_modified"], 123456)

    def test_blackboard_html_content_becomes_clean_text(self):
        text = bb.body_text_from_blackboard({
            "rawText": "<div><h2>Access Control</h2><p>Subjects request access to objects.</p><script>ignored()</script></div>"
        })
        self.assertEqual(text, "Access Control\nSubjects request access to objects.")

    def test_repeated_extension_is_not_added_to_download_name(self):
        path = bb.stable_file_path(Path("course"), "Lecture Notes", 1, "Lecture01.pdf", ".pdf")
        self.assertEqual(path.name, "001_Lecture01.pdf")

    def test_download_validation_rejects_viewer_html_and_bad_pdf_bytes(self):
        with self.assertRaisesRegex(RuntimeError, "HTML response"):
            bb.validate_download_body(b"<!doctype html><title>Viewer</title>", "Lecture.pdf", "text/html")
        with self.assertRaisesRegex(RuntimeError, "not a PDF"):
            bb.validate_download_body(b"not a pdf", "Lecture.pdf", "application/octet-stream")
        bb.validate_download_body(b"%PDF-1.7\ncontent", "Lecture.pdf", "application/pdf")

    def test_modified_blackboard_item_skips_only_when_local_hash_matches(self):
        with tempfile.TemporaryDirectory(prefix="blackboard-incremental-") as directory:
            root = Path(directory)
            file = root / "Lecture.pdf"
            file.write_bytes(b"%PDF-1.7 content")
            old = {"relative_path": "Lecture.pdf", "sha256": bb.file_sha256(file), "source_modified": 1234}
            self.assertTrue(bb.source_file_is_unchanged(root, old, {"source_modified": 1234}))
            self.assertFalse(bb.source_file_is_unchanged(root, old, {"source_modified": 5678}))
            file.write_bytes(b"%PDF-1.7 changed")
            self.assertFalse(bb.source_file_is_unchanged(root, old, {"source_modified": 1234}))

    def test_course_discovery_preserves_order_deduplicates_and_ignores_other_hosts(self):
        rows = [
            {"href": "/ultra/courses/id-1/cl/outline", "label": "Open course", "card_text": "CS1001 Computer Security"},
            {"href": "/ultra/courses/id-1/cl/outline", "label": "CS1001 Computer Security"},
            {"href": "/ultra/courses/id-2/cl/outline", "label": "CS1002"},
            {"href": "https://other.test/ultra/courses/id-3/cl/outline", "label": "Other course"},
        ]
        result = bb.course_entries_from_rows(rows, "https://learn.test/ultra/course")
        self.assertEqual([item["name"] for item in result], ["CS1001 Computer Security", "CS1002"])
        self.assertEqual([item["course_id"] for item in result], ["id-1", "id-2"])

    def test_readable_course_name_combines_code_and_title_lines(self):
        self.assertEqual(
            bb.readable_course_name("Open course", "CS1001\nNetwork Security\nAY2099-00 Trimester 1", "id-1"),
            "CS1001 Network Security",
        )
        self.assertEqual(
            bb.readable_course_name("NT2001-NETWORK SECURITY", "Open course", "id-2"),
            "NT2001 Network Security",
        )
        self.assertEqual(
            bb.readable_course_name("View content", "CR3001\nApplied Cryptography\nOpen course", "id-3"),
            "CR3001 Applied Cryptography",
        )

    def test_course_folder_names_are_safe_and_disambiguated(self):
        self.assertEqual(bb.course_folder_name("CS1001: Security", "_123_1"), "CS1001_ Security")

    def test_course_folders_use_clean_names_and_only_add_ids_on_collision(self):
        with tempfile.TemporaryDirectory(prefix="blackboard-course-path-") as directory:
            root = Path(directory)
            folder = bb.course_folder_path(root, "CS1001 Computer Security", "course-1")
            self.assertEqual(folder, root / "CS1001 Computer Security")
            folder.mkdir()
            (folder / "blackboard-manifest.json").write_text(
                json.dumps({"platform": "blackboard-ultra", "course_id": "course-1", "items": []}),
                encoding="utf-8")
            same_course = bb.course_folder_path(root, "CS1001 Computer Security", "course-1")
            same_by_id = bb.course_folder_path(root, "CS1001", "course-1")
            duplicate_course = bb.course_folder_path(root, "CS1001 Computer Security", "course-2")
            self.assertEqual(same_course, folder)
            self.assertEqual(same_by_id, folder)
            self.assertEqual(duplicate_course, root / "CS1001 Computer Security__course-2")

    def test_include_filters_are_case_insensitive_and_match_any_term(self):
        rows = [
            {"label": "Lecture 1.pdf", "section": "Course Content"},
            {"label": "Tutorial 1.pdf", "section": "Practice"},
            {"label": "Assignment Brief.pdf", "section": "Assignments"},
        ]
        result = bb.filter_materials(rows, ["lecture", "tutorial"])
        self.assertEqual([row["label"] for row in result], ["Lecture 1.pdf", "Tutorial 1.pdf"])

    def test_empty_course_scan_is_recorded_without_failure_and_can_rescan(self):
        manifest = {"items": []}
        bb.record_empty_scan(manifest, ["Lecture", "Tutorial"])
        self.assertEqual(manifest["scan_status"], "no_matching_materials")
        self.assertEqual(manifest["matched_count"], 0)
        self.assertIn("rescanned next run", manifest["scan_message"])
        bb.record_empty_scan(manifest, None)
        self.assertEqual(manifest["scan_status"], "no_visible_materials")

    def test_angular_course_cards_become_direct_blackboard_course_routes(self):
        rows = [{
            "href": "javascript:void(0);",
            "label": "NT2001-NETWORK SECURITY",
            "course_id": "_300_1",
            "display_id": "NT2001",
            "card_text": "NT2001\nNT2001-NETWORK SECURITY",
        }]
        result = bb.course_entries_from_rows(rows, "https://learn.test/ultra/course")
        self.assertEqual(result[0]["name"], "NT2001 Network Security")
        self.assertEqual(result[0]["course_id"], "_300_1")
        self.assertEqual(result[0]["url"], "https://learn.test/ultra/courses/_300_1/outline")

    def test_safe_name_guards_windows_reserved_names_and_dots(self):
        self.assertEqual(bb.safe_name("CON"), "_CON")
        self.assertEqual(bb.safe_name("nul.pdf"), "_nul.pdf")
        self.assertEqual(bb.safe_name("com1.txt"), "_com1.txt")
        self.assertEqual(bb.safe_name("..."), "attachment")

    def test_assignment_record_resolves_relative_urls_and_reads_item_body_fallback(self):
        bb.set_host("https://learn.test")
        item = {
            "id": "_901_1",
            "title": "Lab 2",
            "contentHandler": "resource/x-bb-assignment",
            "contentDetail": {"resource/x-bb-assignment": {"gradingColumn": {"possible": 20.0, "dueDate": "2026-07-01"}}},
            "body": {
                "rawText": '<p>Read carefully.</p><a data-bbfile="{&quot;displayName&quot;:&quot;Lab2.pdf&quot;,&quot;resourceUrl&quot;:&quot;/bbcswebdav/lab2.pdf&quot;}"></a>'
            },
        }
        record = bb.assessment_record_from_item(item)
        self.assertEqual(record["points"], 20.0)
        self.assertEqual(record["due"], "2026-07-01")
        self.assertIn("Read carefully.", record["instructions_text"])
        self.assertTrue(record["instructions_sha256"])
        self.assertEqual(record["files"][0]["href"], "https://learn.test/bbcswebdav/lab2.pdf")
        self.assertEqual(record["files"][0]["source_key"], "https://learn.test/bbcswebdav/lab2.pdf")

    def test_collect_assignments_and_materials_traverse_learning_modules(self):
        bb.set_host("https://learn.test")
        tree = {
            "ROOT": [
                {"id": "_m1", "title": "Module 1", "contentHandler": "resource/x-bb-module", "visibility": "VISIBLE", "position": 0}
            ],
            "_m1": [
                {
                    "id": "_f1",
                    "courseId": "_c1",
                    "title": "Slide1.pdf",
                    "contentHandler": "resource/x-bb-file",
                    "visibility": "VISIBLE",
                    "position": 0,
                    "contentDetail": {"resource/x-bb-file": {"file": {"fileName": "Slide1.pdf", "permanentUrl": "/bbcswebdav/slide1.pdf"}}},
                },
                {
                    "id": "_a1",
                    "title": "Assignment 1",
                    "contentHandler": "resource/x-bb-assignment",
                    "visibility": "VISIBLE",
                    "position": 1,
                    "body": {"rawText": "<p>Submit PDF</p>"},
                },
            ],
        }

        async def fake_children(context, course_id, parent_id, timeout_ms):
            return tree.get(parent_id, [])

        with patch.object(bb, "course_content_children", new=AsyncMock(side_effect=fake_children)):
            found_assignments = asyncio.run(bb.collect_assignments(None, "_c1", 5000, max_depth=4))
            found_materials = asyncio.run(bb.discover_course_materials(None, "_c1", "https://learn.test/ultra/courses/_c1/outline", 5000, max_depth=4))
        self.assertEqual([a["title"] for a in found_assignments], ["Assignment 1"])
        self.assertEqual(found_assignments[0]["path"], ["Module 1", "Assignment 1"])
        self.assertEqual([m["label"] for m in found_materials], ["Slide1.pdf"])

    def test_explicit_missing_config_argument_errors(self):
        with patch.object(sys, "argv", ["blackboard_batch_download.py", "--all-courses", "--config", "does-not-exist-config.json"]):
            with self.assertRaises(SystemExit) as ctx:
                bb.main()
            self.assertNotEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
