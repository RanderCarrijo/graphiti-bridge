import tempfile
import unittest
from pathlib import Path

from bridge.audit import inspect_vault


class AuditTests(unittest.TestCase):
    def test_counts_and_preserves_all_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("Projects/p", "raw/p"):
                (root / folder).mkdir(parents=True)
            fixture = {
                "Projects/p/entity.md": b"<!-- graphiti:start -->\nManaged\n<!-- graphiti:end -->\nHuman",
                "Projects/p/broken.md": b"<!-- graphiti:start -->",
                "Projects/p/handwritten.md": b"Human only",
                "Projects/p/.hidden.md.icloud": b"",
                "raw/.ingest-state.json": b"{}",
                "raw/p/document.PDF": b"fixture",
                "raw/p/image.png": b"fixture",
                "raw/_README.md": b"documentation",
            }
            for name, value in fixture.items():
                (root / name).write_bytes(value)
            before = {name: ((root / name).stat().st_mtime_ns, value) for name, value in fixture.items()}
            report = inspect_vault(root)
            self.assertEqual(report["managed_notes"], 1)
            self.assertEqual(report["unmanaged_markdown"], 1)
            self.assertEqual(report["ambiguous_markers"], 1)
            self.assertEqual(report["raw_supported"], 1)
            self.assertEqual(report["raw_unsupported"], 1)
            self.assertTrue(report["legacy_state_present"])
            self.assertEqual(report["unavailable"], 1)
            after = {str(path.relative_to(root)).replace("\\", "/"): (path.stat().st_mtime_ns, path.read_bytes())
                     for path in root.rglob("*") if path.is_file()}
            self.assertEqual(before, after)
