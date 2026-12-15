"""Run the real publisher against an in-memory filesystem and synthetic course."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
import json
import sys
import io

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_bilingual as pub


TEMPLATE = """<html><head><title>Fixture</title><script type="application/json"
 id="course-delivery-identity">{}</script></head><body><div class="layout">
 <main></main><aside class="sidebar"><h2>Fixture</h2><div id="status"></div>
 <nav class="page-nav"></nav></aside></div></body></html>"""
REAL_TEMPLATE = (Path(__file__).resolve().parents[1] / "templates" / "reader.html").read_text(encoding="utf-8")


class PublishNotesTests(TestCase):
    def setUp(self):
        self.root = Path("fixture")
        self.work = self.root / "authoring"
        self.source = self.root / "Fixture.pdf"
        self.translation = self.work / "translation.md"
        self.spec = dict(key="fixture", course="TEST Course", seq="01", topic_en="Notes",
                         topic_zh="学习", source=str(self.source), translation=str(self.translation),
                         pages=1, unit_id="test-unit")
        folder = self.root / self.spec["course"] / "Bilingual"
        self.nb_path = folder / "01_Notes_Bilingual_Notes.ipynb"
        self.reader = folder / "01_Notes_Bilingual_Reader.html"
        tool_dir = self.root / "tools"
        self.files = {folder / "Page_Images_Notes/page-001.png": b"image",
                      tool_dir / "terms.tsv": b"", tool_dir / "reader.css": b"",
                      tool_dir / "reader.js": b""}
        def write(path, value, encoding):
            self.files[path] = value.encode(encoding)
            return len(value)
        def temporary_file(*, dir, prefix, suffix, newline=None, **kwargs):
            self.assertIn(newline, (None, "", "\n", "\r", "\r\n"))
            file = io.StringIO()
            file.name = str(dir / (prefix + "staged" + suffix))
            def close():
                self.files[Path(file.name)] = file.getvalue().encode()
                io.StringIO.close(file)
            file.close = close
            return file
        def replace(stage, target):
            self.assertEqual(stage.parent, target.parent)
            self.assertNotEqual(stage, target)
            self.files[target] = self.files.pop(stage)
        for mock in (patch.object(pub, "ROOT", self.root), patch.object(pub, "TOOLS", tool_dir),
                     patch.object(Path, "exists", lambda p: p in self.files),
                     patch.object(Path, "read_bytes", lambda p: self.files[p]),
                     patch.object(Path, "read_text", lambda p, encoding: self.files[p].decode(encoding)),
                     patch.object(pub.tempfile, "NamedTemporaryFile", temporary_file),
                     patch.object(Path, "replace", replace),
                     patch.object(Path, "write_text", write)):
            mock.start()
            self.addCleanup(mock.stop)
        self.set_source("Teacher page")
        self.files[self.translation] = "@@PAGE 1\n### 学习目标\n\nThis is the translation.".encode()
        self.publish()

    def set_source(self, text):
        self.files[self.source] = text.encode()
        data = dict(sha256=pub.digest(text), page_count=1, pages=[text])
        self.files[self.work / "fixture.source.json"] = json.dumps(data).encode()

    def publish(self):
        pub.publish(self.spec, self.work, TEMPLATE)
        return json.loads(self.files[self.nb_path])

    def save(self, notebook):
        self.files[self.nb_path] = json.dumps(notebook, ensure_ascii=False).encode()

    def test_legacy_intro_and_metadata_survive_republication_and_replacement(self):
        doc = json.loads(self.files[self.nb_path])
        intro = doc["cells"][0]
        intro["id"] = "my-stable-intro"
        intro["source"] += ["\nMy handwritten margin note."]
        intro["metadata"] = {"tags": ["personal"]}
        intro["attachments"] = {"example.txt": {"text/plain": "Intro attachment"}}
        doc["metadata"]["tutorial_solutions"] = {"question_ids": ["A"]}
        doc["metadata"]["language_info"]["version"] = "3.10"
        doc["metadata"]["course_delivery"]["presentation"]["custom"] = "theme"
        pair = doc["metadata"]["courseware_pairs"][0]
        pair["bookmark"] = "blue"
        page = doc["cells"][2]
        page["attachments"] = {"sketch.txt": {"text/plain": "My diagram"}}
        page["metadata"]["tags"] = ["practice"]
        page["metadata"]["courseware"]["custom"] = "my value"
        self.save(doc)
        for version in ("same", "replacement", "retry"):
            if version == "replacement":
                self.set_source("Revised teacher page")
                self.spec["source_revision"] = "v2"
            result = self.publish()
            self.assertEqual(result["cells"][0]["id"], intro["id"])
            self.assertEqual(pub.celltext(result["cells"][0]), pub.celltext(intro))
            self.assertEqual(result["cells"][0]["attachments"], intro["attachments"])
            self.assertEqual(result["cells"][0]["metadata"]["tags"], ["personal"])
            generated_hash = result["cells"][0]["metadata"]["courseware"]["generated_sha256"]
            self.assertNotEqual(generated_hash, pub.digest(pub.celltext(intro)))
            self.assertEqual(result["cells"][2]["attachments"], page["attachments"])
            self.assertEqual(result["cells"][2]["metadata"], {**page["metadata"], "courseware": {
                **page["metadata"]["courseware"], "source_sha256": pub.sha(self.source)}})
            for key in ("tutorial_solutions", "language_info"):
                self.assertEqual(result["metadata"][key], doc["metadata"][key])
            self.assertEqual(result["metadata"]["course_delivery"]["presentation"]["custom"], "theme")
            self.assertEqual(result["metadata"]["courseware_pairs"][0]["bookmark"], "blue")
            self.assertIn("This is the translation.", self.files[self.reader].decode())

    def test_current_intro_edits_and_edited_page_conflict(self):
        doc = json.loads(self.files[self.nb_path])
        for c in (doc["cells"][0], doc["cells"][2]):
            c["source"].append("\nA personal note.")
        self.save(doc)
        result = self.publish()
        self.assertEqual(result["cells"][0], doc["cells"][0])
        self.assertEqual(result["cells"][2], doc["cells"][2])
        self.assertIn("A personal note.", self.files[self.reader].decode())
        self.set_source("Revised teacher page")
        self.spec["source_revision"] = "v2"
        outputs = (self.files[self.nb_path], self.files[self.reader])
        with self.assertRaisesRegex(RuntimeError, "manual merge"):
            self.publish()
        self.assertEqual(outputs, (self.files[self.nb_path], self.files[self.reader]))

    def test_removed_page_with_unchanged_text_still_protects_attachments(self):
        doc = json.loads(self.files[self.nb_path])
        doc["cells"][1]["attachments"] = {"notes.txt": {"text/plain": "Writeup"}}
        self.save(doc)
        self.set_source("Teacher removed the old page")
        self.spec.update(source_revision="v2", old_page_for_new={"1": None})
        with self.assertRaisesRegex(RuntimeError, "preserve/merge"):
            self.publish()
        self.assertEqual(json.loads(self.files[self.nb_path]), doc)

    def test_republishing_an_inserted_page_keeps_its_pair_and_cell_ids(self):
        self.set_source("New teacher page")
        self.spec.update(source_revision="v2", old_page_for_new={"1": None})
        revised = self.publish()
        pair_id = revised["metadata"]["courseware_pairs"][0]["pair_id"]
        self.assertEqual(pair_id, "fixture-v2-p001")
        revised["cells"][2]["id"] = "stable-page-translation"
        revised["cells"][2]["source"].append("\nPersonal note on the new page.")
        self.save(revised)
        for key in ("source_revision", "old_page_for_new"):
            self.spec.pop(key)
        result = self.publish()
        self.assertEqual(result["cells"][2], revised["cells"][2])
        self.assertEqual(result["metadata"]["courseware_pairs"][0]["pair_id"], pair_id)
        self.assertEqual(result["metadata"]["course_delivery"]["revision"], "v2")

    def test_pristine_intro_and_page_update_on_replacement(self):
        old = json.loads(self.files[self.nb_path])
        self.spec.update(source_revision="v2", topic_zh="新题目")
        self.set_source("Revised teacher page")
        result = self.publish()
        self.assertIn("新题目", pub.celltext(result["cells"][0]))
        self.assertEqual(result["metadata"]["course_delivery"]["revision"], "v2")
        self.assertEqual(result["metadata"]["course_delivery"]["subject_label"], "新题目")
        self.assertEqual(result["metadata"]["course_delivery"]["presentation"]["topic"], "新题目")
        self.assertIn("Revised teacher page", pub.celltext(result["cells"][1]))
        for before, after in zip(old["cells"], result["cells"]):
            self.assertEqual(before["id"], after["id"])
            self.assertEqual(after["metadata"]["courseware"]["generated_sha256"], pub.digest(pub.celltext(after)))

    def test_legacy_intro_updates_count_and_keeps_only_personal_suffix(self):
        doc = json.loads(self.files[self.nb_path])
        first = doc["cells"][0]
        first["metadata"].pop("courseware")
        first["source"].append("\nMy handwritten 1-page summary.\n")
        self.save(doc)
        self.spec.update(pages=2, source_revision="v2", topic_zh="修订")
        self.set_source("Two-page revision")
        self.files[self.work / "fixture.source.json"] = json.dumps(dict(
            sha256=pub.sha(self.source), page_count=2, pages=["Revised page", "New page"])).encode()
        self.files[self.nb_path.parent / "Page_Images_Notes/page-002.png"] = b"image"
        self.files[self.translation] += "\n@@PAGE 2\n### 新页\n\nSecond page translation.".encode()
        result = self.publish()
        self.assertIn("全部2个PDF物理页", pub.celltext(result["cells"][0]))
        self.assertNotIn("全部1个PDF物理页", pub.celltext(result["cells"][0]))
        self.assertTrue(pub.celltext(result["cells"][0]).endswith("\nMy handwritten 1-page summary.\n"))
        self.assertIn("2个PDF物理页", result["metadata"]["course_delivery"]["scope_label"])

    def test_unrecognized_manual_intro_conflicts_only_on_source_replacement(self):
        doc = json.loads(self.files[self.nb_path])
        doc["cells"][0]["metadata"] = {"tags": ["personal"]}
        doc["cells"][0]["source"] = ["My version: former source covers 95 pages.\n"]
        self.save(doc)
        self.assertEqual(self.publish()["cells"][0], doc["cells"][0])
        self.set_source("Replacement")
        before = self.files[self.nb_path], self.files[self.reader]
        with self.assertRaisesRegex(RuntimeError, "intro on changed source needs manual merge"):
            self.publish()
        self.assertEqual((self.files[self.nb_path], self.files[self.reader]), before)

    def test_staging_failure_preserves_both_published_outputs(self):
        self.set_source("Revised source")
        before = self.files[self.nb_path], self.files[self.reader]
        real_stage = pub.staged_text
        def fail_second_stage(path, text):
            if path == self.reader:
                raise OSError("disk full")
            return real_stage(path, text)
        with patch.object(pub, "staged_text", side_effect=fail_second_stage):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.publish()
        self.assertEqual((self.files[self.nb_path], self.files[self.reader]), before)

    def test_real_reader_template_contains_every_reader_js_control_and_works_without_terms_tsv(self):
        self.files.pop(self.root / "tools" / "terms.tsv", None)
        pub.publish(self.spec, self.work, REAL_TEMPLATE)
        html_out = self.files[self.reader].decode("utf-8")
        soup = pub.BeautifulSoup(html_out, "html.parser")
        for selector in (".toolbar", "[data-mode]", "#fontSize", "#recall", "#print", ".sidebar", "#search", "#pageRange", "#status", "#reset", ".page-nav", ".layout > main"):
            self.assertIsNotNone(soup.select_one(selector), f"Missing {selector} in published reader")
        layout_children = [child.name for child in soup.select_one(".layout").children if getattr(child, "name", None)]
        self.assertEqual(layout_children[:2], ["aside", "main"])
