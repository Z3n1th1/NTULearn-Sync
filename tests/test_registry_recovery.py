"""Exercise PDF registry recovery against isolated example course manifests."""
import hashlib
import json
import shutil
import sys
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from source_registry import mark_manifest_pdf_changes, reconcile_pdf_registry


COURSE = "CR3001 Cryptography"
KEY = "blackboard-content://_course/_lecture"
DETECTED = "2026-11-26T20:00:00+08:00"
LATER = "2026-11-27T20:00:00+08:00"


class RegistryRecoveryTests(TestCase):
    def setUp(self):
        # Reuse the same private fixture on each run; no real course or registry is edited.
        base = TOOLS / "runs" / "diagnostics" / "registry-recovery-tests" / self._testMethodName
        self.tools = base / ".course-tools"
        self.folder = base / "courses" / COURSE
        courses = self.folder.parent
        if courses.exists():
            for child in courses.iterdir():
                if child.name != COURSE:
                    shutil.rmtree(child)
        for folder in (self.tools, self.folder):
            folder.mkdir(parents=True, exist_ok=True)
        self.registry = self.tools / "bilingual-registry.json"
        self.manifest = self.folder / "blackboard-manifest.json"
        (self.tools / "config.json").write_text(json.dumps({
            "output_root": str(self.folder.parent),
            "profile_dir": str(self.tools / "profile"),
            "course_codes": [],
            "host": "https://learn.example",
        }), encoding="utf-8")
        self.write(self.registry, {"schema": "ntu-bilingual-required-v1",
                                   "policy_effective": "2026-11-18", "required": {}})

    def write(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def row(self, name, *, status="skipped_duplicate", downloaded=None, key=KEY):
        filename = name + ".pdf"
        pdf_bytes = b"%PDF-1.4\n" + name.encode() + b"\n%%EOF"
        (self.folder / filename).write_bytes(pdf_bytes)
        row = dict(title=filename, relative_path=filename, source_key=key, status=status,
                   sha256=hashlib.sha256(pdf_bytes).hexdigest(), source_kind="file_attachment")
        if downloaded:
            row["downloaded_at"] = downloaded
        return row

    def saved_manifest(self, *rows):
        data = {"course": COURSE, "course_id": "_course", "items": list(rows)}
        self.write(self.manifest, data)
        return data

    def reconcile(self, report=None):
        result = reconcile_pdf_registry(self.tools, report)
        self.assertEqual(result, json.loads(self.registry.read_text(encoding="utf-8")))
        return result["required"]

    def test_interrupted_manifest_commit_recovered_offline_and_on_retry(self):
        prior = {"items": []}
        current = self.saved_manifest(self.row("lecture", status="downloaded"))
        mark_manifest_pdf_changes(prior, current, DETECTED)
        self.write(self.manifest, current)  # A crash here loses the online sync report.
        expected = self.reconcile()
        self.assertEqual(expected[KEY]["source_sha256"], current["items"][0]["sha256"])
        self.assertEqual(expected[KEY]["detected_at"], DETECTED)
        self.assertEqual(expected[KEY]["reason"], "new")
        retry = deepcopy(current)
        retry["items"][0]["status"] = "skipped_duplicate"
        mark_manifest_pdf_changes(current, retry, LATER)
        self.write(self.manifest, retry)
        self.assertEqual(self.reconcile(), expected)

    def test_policy_date_is_singapore_local_and_verification_does_not_promote_legacy(self):
        boundary = self.row("eligible", downloaded="2026-11-17T16:00:00+00:00")
        old = self.row("legacy", key="legacy", downloaded="2026-11-17T15:59:59+00:00")
        undated = self.row("unknown", key="unknown")
        for row in (old, undated):
            row["verified_at_sgt"] = LATER
        superseded = self.row("retired", key="old", status="superseded", downloaded=DETECTED)
        failed = {"source_key": KEY, "status": "failed", "attempted_at": LATER}
        self.saved_manifest(boundary, old, undated, superseded, failed)
        records = self.reconcile()
        self.assertEqual(set(records), {KEY})
        self.assertEqual(records[KEY]["source_sha256"], boundary["sha256"])

    def test_reports_are_bound_to_current_version_and_replay_is_idempotent(self):
        old = self.row("first", status="superseded", downloaded="2026-11-12T09:00:00+08:00")
        latest = self.row("replacement")
        self.saved_manifest(old, latest)

        def report(row, stamp):
            return {"finished_at_sgt": stamp, "courses": [{"course": COURSE, "items": [
                {"source_key": KEY, "title": row["title"], "relative_path": row["relative_path"],
                 "new_sha256": row["sha256"], "status": "changed", "old_sha256": old["sha256"],
                 "actual_local_sha256": row["sha256"], "local_integrity_ok": True}]}]}

        expected = self.reconcile(report(latest, DETECTED))
        self.assertEqual(expected[KEY]["source_sha256"], latest["sha256"])
        self.assertEqual(expected[KEY]["reason"], "changed")
        self.assertEqual(self.reconcile(report(old, LATER)), expected)
        self.assertEqual(self.reconcile(report(latest, LATER)), expected)

    def test_same_key_reversion_to_content_duplicate_without_download_timestamp(self):
        original = self.row("version-one", status="superseded", downloaded=DETECTED)
        replacement = self.row("version-two", downloaded=DETECTED)
        before = self.saved_manifest(original, replacement)
        self.assertEqual(self.reconcile()[KEY]["source_sha256"], replacement["sha256"])
        reverted = self.row("version-one", status="duplicate")
        current = self.saved_manifest(original, replacement, reverted)
        mark_manifest_pdf_changes(before, current, LATER)
        self.write(self.manifest, current)
        records = self.reconcile()
        self.assertEqual(records[KEY]["source_sha256"], original["sha256"])
        self.assertEqual(records[KEY]["reason"], "changed")
        self.assertEqual(records[KEY]["detected_at"], LATER)
