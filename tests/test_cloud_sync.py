import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import cloud_sync as sync
from backend.category_model import copy_category_fields, set_record_categories


class CloudSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.library = self.root / "library"
        self.remote = self.root / "remote"
        self.config = {"provider": "local", "local_dir": str(self.remote)}
        self.db = sync.new_manifest_db()
        for name in ("A", "B"):
            self.db["categories"][name] = {
                "id": name, "name": name, "parentId": "",
                "updatedAt": "2026-01-01T00:00:00+00:00",
            }
        record = {
            "id": "example", "title": "Example", "folder": "papers/example",
            "categoryId": "A",
        }
        self.db["papers"]["example"] = record
        sync.normalize_db(self.db)
        self.paper = self.library / record["folder"]
        self.paper.mkdir(parents=True)
        (self.paper / "paper.pdf").write_bytes(b"%PDF-test")
        sync.write_json(self.paper / "metadata.json", copy_category_fields({"title": "Example"}, record))
        sync.write_json(self.paper / "highlights.json", [])
        sync.write_json(self.paper / "discussion.json", {"threads": []})
        (self.paper / "notes.md").write_text("Original notes", encoding="utf-8")
        sync.write_json(self.library / "library_db.json", self.db)

    def traced_sync(self, library=None):
        reads, writes, progress = [], [], []
        original_read, original_write = sync.remote_read, sync.remote_write

        def read(config, path):
            data = original_read(config, path)
            reads.append(path)
            return data

        def write(config, path, data):
            original_write(config, path, data)
            writes.append(path)

        with patch.object(sync, "remote_read", side_effect=read), patch.object(
            sync, "remote_write", side_effect=write
        ):
            result = sync.sync_library(library or self.library, self.config, progress.append)
        self.assertEqual(result["filesDownloaded"], len(reads))
        self.assertEqual(result["filesUploaded"], len(writes))
        self.assertEqual(result["downloaded"], reads.count("papers/example/paper.pdf"))
        self.assertEqual(result["uploaded"], writes.count("papers/example/paper.pdf"))
        self.assertEqual(progress[-1]["filesUploaded"], len(writes))
        self.assertEqual(progress[-1]["filesDownloaded"], len(reads))
        self.assertEqual(progress[-1]["result"], result)
        self.assertNotIn("_transfer_stats", self.config)
        return result, reads, writes, progress

    def test_unchanged_sync_performs_no_uploads_and_preserves_local_files(self):
        first, _, writes, _ = self.traced_sync()
        self.assertIn(sync.MANIFEST_NAME, writes)
        self.assertIn(sync.SYNC_INDEX_NAME, writes)
        self.assertEqual(first["uploaded"], 1)
        paths = [self.library / "library_db.json", self.library / sync.SYNC_INDEX_NAME]
        paths += list(self.paper.iterdir())
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
        for _ in range(2):
            result, _, writes, _ = self.traced_sync()
            self.assertEqual(writes, [])
            self.assertEqual(result["filesUploaded"], 0)
            self.assertEqual(result["uploaded"], 0)
        self.assertEqual(before, {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths})

    def test_hash_state_changes_only_when_content_changes(self):
        with patch.object(sync, "utc_now", return_value="2026-01-01T00:00:00+00:00"):
            original = sync.update_paper_sync_hash(self.paper)
        paths = [self.paper / name for name in ("highlights.json", "discussion.json", "sync_hash.json")]
        before = {path: path.stat().st_mtime_ns for path in paths}
        with patch.object(sync, "utc_now", return_value="2026-02-01T00:00:00+00:00"):
            self.assertEqual(sync.update_paper_sync_hash(self.paper), original)
            self.assertEqual(before, {path: path.stat().st_mtime_ns for path in paths})
            sync.write_json(self.paper / "highlights.json", [{"id": "new", "text": "Important"}])
            changed = sync.update_paper_sync_hash(self.paper)
        self.assertNotEqual(changed["highlightsHash"], original["highlightsHash"])
        self.assertNotEqual(changed["updatedAt"], original["updatedAt"])
        self.assertEqual(changed["discussionHash"], original["discussionHash"])

    def test_replica_download_does_not_upload_pdf_or_republish_index(self):
        self.traced_sync()
        replica = self.root / "replica"
        result, _, writes, _ = self.traced_sync(replica)
        self.assertEqual(result["downloaded"], 1)
        self.assertEqual(writes, [])
        self.assertEqual((replica / "papers/example/paper.pdf").read_bytes(), b"%PDF-test")
        self.assertEqual(self.traced_sync(replica)[2], [])
        self.assertEqual(self.traced_sync()[2], [])

    def test_identical_save_and_mtime_changes_do_not_publish_index(self):
        self.traced_sync()
        for path in [self.library / "library_db.json", *self.paper.iterdir()]:
            os.utime(path, (1800000000, 1800000000))
        # Server-side saves may reorder manifest keys without changing data.
        db_path = self.library / "library_db.json"
        db_path.write_text(json.dumps(self.db, sort_keys=True), encoding="utf-8")
        self.assertEqual(self.traced_sync()[2], [])

    def test_local_notes_edit_uploads_only_notes_and_index(self):
        self.traced_sync()
        notes = self.paper / "notes.md"
        notes.write_text("Edited locally", encoding="utf-8")
        os.utime(notes, (1900000000, 1900000000))
        _, _, writes, _ = self.traced_sync()
        self.assertEqual(writes, ["papers/example/notes.md", sync.SYNC_INDEX_NAME])
        self.assertEqual(self.traced_sync()[2], [])

    def test_remote_notes_edit_is_not_echoed_back(self):
        self.traced_sync()
        notes = self.remote / "papers/example/notes.md"
        notes.write_text("Edited remotely", encoding="utf-8")
        os.utime(notes, (1900000000, 1900000000))
        index = sync.read_json(self.remote / sync.SYNC_INDEX_NAME, {})
        index["files"]["papers/example/notes.md"] = sync.file_index_entry(notes)
        sync.write_json(self.remote / sync.SYNC_INDEX_NAME, index)
        _, reads, writes, _ = self.traced_sync()
        self.assertIn("papers/example/notes.md", reads)
        self.assertEqual(writes, [])
        self.assertEqual((self.paper / "notes.md").read_text(encoding="utf-8"), "Edited remotely")

    def test_category_repair_uploads_only_metadata_and_control_files(self):
        self.traced_sync()
        db = sync.read_json(self.library / "library_db.json", {})
        set_record_categories(db["papers"]["example"], ["B"], "2026-02-01T00:00:00+00:00")
        sync.write_json(self.library / "library_db.json", db)
        _, _, writes, _ = self.traced_sync()
        self.assertEqual(set(writes), {
            "papers/example/metadata.json", sync.MANIFEST_NAME, sync.SYNC_INDEX_NAME,
        })
        self.assertEqual(len(writes), 3)
        self.assertEqual(sync.read_json(self.remote / "papers/example/metadata.json", {})["categoryIds"], ["B"])
        self.assertEqual(self.traced_sync()[2], [])

    def test_downloaded_metadata_repair_is_counted_without_pdf_reupload(self):
        self.traced_sync()
        metadata_path = self.remote / "papers/example/metadata.json"
        metadata = sync.read_json(metadata_path, {})
        metadata["title"] = "Remote edit"
        metadata["categoryIds"] = ["B"]
        metadata["category"] = "B"
        metadata["categoryMemberships"] = {"B": {"present": True, "updatedAt": "2026-02-01T00:00:00+00:00"}}
        sync.write_json(metadata_path, metadata)
        os.utime(metadata_path, (1900000000, 1900000000))
        index = sync.read_json(self.remote / sync.SYNC_INDEX_NAME, {})
        index["files"]["papers/example/metadata.json"] = sync.file_index_entry(metadata_path)
        sync.write_json(self.remote / sync.SYNC_INDEX_NAME, index)
        _, reads, writes, progress = self.traced_sync()
        self.assertIn("papers/example/metadata.json", reads)
        self.assertEqual(writes, ["papers/example/metadata.json", sync.SYNC_INDEX_NAME])
        self.assertTrue(any(item["step"] == "finalize" and item.get("currentFile") == writes[0] for item in progress))
        repaired = sync.read_json(metadata_path, {})
        self.assertEqual(repaired["title"], "Remote edit")
        self.assertEqual(repaired["categoryIds"], ["A"])
        self.assertEqual(self.traced_sync()[2], [])

    def test_category_merge_does_not_mask_newer_remote_metadata(self):
        self.traced_sync()
        remote_db = sync.read_json(self.remote / sync.MANIFEST_NAME, {})
        set_record_categories(remote_db["papers"]["example"], ["B"], "2026-02-01T00:00:00+00:00")
        sync.write_json(self.remote / sync.MANIFEST_NAME, remote_db)
        metadata_path = self.remote / "papers/example/metadata.json"
        metadata = sync.read_json(metadata_path, {})
        metadata["title"] = "Keep the newer remote title"
        copy_category_fields(metadata, remote_db["papers"]["example"])
        sync.write_json(metadata_path, metadata)
        os.utime(metadata_path, (1900000000, 1900000000))
        index = sync.read_json(self.remote / sync.SYNC_INDEX_NAME, {})
        index["files"][sync.MANIFEST_NAME] = sync.file_index_entry(self.remote / sync.MANIFEST_NAME)
        index["files"]["papers/example/metadata.json"] = sync.file_index_entry(metadata_path)
        sync.write_json(self.remote / sync.SYNC_INDEX_NAME, index)
        _, _, writes, _ = self.traced_sync()
        self.assertEqual(writes, [])
        local_metadata = sync.read_json(self.paper / "metadata.json", {})
        self.assertEqual(local_metadata["title"], metadata["title"])
        self.assertEqual(local_metadata["categoryIds"], ["B"])
        self.assertEqual(self.traced_sync()[2], [])

    def test_downloaded_legacy_highlights_repair_only_json_and_hash_state(self):
        self.traced_sync()
        highlights = self.remote / "papers/example/highlights.json"
        sync.write_json(highlights, [{"id": "legacy", "text": "Remote highlight"}])
        os.utime(highlights, (1900000000, 1900000000))
        index = sync.read_json(self.remote / sync.SYNC_INDEX_NAME, {})
        index["files"]["papers/example/highlights.json"] = sync.file_index_entry(highlights)
        sync.write_json(self.remote / sync.SYNC_INDEX_NAME, index)
        _, reads, writes, _ = self.traced_sync()
        self.assertIn("papers/example/highlights.json", reads)
        self.assertEqual(set(writes), {
            "papers/example/highlights.json", "papers/example/sync_hash.json", sync.SYNC_INDEX_NAME,
        })
        self.assertEqual(len(writes), 3)
        self.assertTrue(sync.read_json(highlights, [])[0]["hash"])
        self.assertEqual(self.traced_sync()[2], [])

    def test_legacy_index_migration_counts_reads_and_writes(self):
        self.traced_sync()
        # An invalid old index follows the same migration path as a missing one.
        (self.remote / sync.SYNC_INDEX_NAME).write_text("invalid", encoding="utf-8")
        _, _, writes, _ = self.traced_sync()
        self.assertEqual(writes, [sync.SYNC_INDEX_NAME])
        self.assertEqual(self.traced_sync()[2], [])

    def test_webdav_accounting_includes_control_files_but_not_mkcol(self):
        self.config = {"provider": "webdav", "webdav_url": "https://example.test/dav"}
        files, requests = {}, []

        def request(config, method, path, data=None):
            requests.append((method, path))
            if method == "MKCOL":
                return b""
            if method == "PUT":
                files[path] = data
                return b""
            if path not in files:
                raise RuntimeError("WebDAV GET failed: HTTP 404")
            return files[path]

        with patch.object(sync, "webdav_request", side_effect=request):
            result, _, writes, _ = self.traced_sync()
            self.assertEqual(result["filesUploaded"], sum(method == "PUT" for method, _ in requests))
            self.assertGreater(len(requests), len(writes))
            requests.clear()
            result, _, writes, _ = self.traced_sync()
            self.assertEqual(writes, [])
            self.assertTrue(all(method == "GET" for method, _ in requests))
            self.assertEqual(result["filesDownloaded"], 2)

    def test_skipped_and_failed_uploads_are_not_counted(self):
        stats = sync.new_transfer_stats()
        config = {**self.config, "_transfer_stats": stats}
        sync.upload_sync_file(self.library, config, "papers/example/missing")
        self.assertEqual(stats["filesUploaded"], 0)
        webdav = {**config, "provider": "webdav", "webdav_url": "https://example.test/dav"}
        with patch.object(sync, "webdav_request", side_effect=RuntimeError("failed")):
            with self.assertRaises(RuntimeError):
                sync.remote_write(webdav, "file.json", b"{}")
        self.assertEqual(stats["filesUploaded"], 0)


if __name__ == "__main__":
    unittest.main()
