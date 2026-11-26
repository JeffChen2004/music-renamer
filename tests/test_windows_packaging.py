"""Packaging policy tests; no build, GUI, external dependency install or media IO."""
import copy
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import runpy
import struct
import tempfile
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile


P = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/windows/bundle_policy.py"))


class PackagingPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.source = self.root / "input.dll"
        self.source.write_bytes(b"test binary")
        self.toc = [(p.removeprefix("_internal/"), str(self.source), "BINARY") for p in P["EXCLUDED"]]
        self.toc.append(("PySide6/Qt6Gui.dll", str(self.source), "BINARY"))

    def test_exact_thirteen_removed_and_other_binary_preserved(self):
        kept, audit = P["filter_binaries"](self.toc)
        self.assertEqual(kept, self.toc[-1:])
        self.assertEqual({r["path"] for r in audit}, set(P["EXCLUDED"]))
        self.assertEqual(len(audit), 13)
        self.assertTrue(all(r["sha256"] == hashlib.sha256(b"test binary").hexdigest() for r in audit))

    def test_every_missing_exclusion_fails_before_mutation(self):
        for index in range(13):
            with self.subTest(index=index), self.assertRaisesRegex(RuntimeError, "Missing"):
                P["filter_binaries"](self.toc[:index] + self.toc[index + 1:])
        self.assertEqual(self.source.read_bytes(), b"test binary")

    def test_relocated_or_duplicate_or_case_changed_copy_rejected(self):
        for extra in [self.toc[0], ("other/VCRUNTIME140.dll", str(self.source), "BINARY"),
                      ("PySide6/qpdf.dll", str(self.source), "BINARY")]:
            with self.subTest(extra=extra), self.assertRaises(RuntimeError):
                P["filter_binaries"](self.toc + [extra])
        changed = list(self.toc)
        changed[0] = (changed[0][0].lower(), str(self.source), "BINARY")
        with self.assertRaises(RuntimeError):
            P["filter_binaries"](changed)

    def test_path_traversal_and_absolute_destinations_rejected(self):
        for path in ["../a.dll", "C:/a.dll", "/a.dll", "a//b.dll", "a/./b.dll"]:
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                P["normalized"](path)

    def test_manifest_records_exact_content_and_normalized_paths(self):
        rows = P["manifest"](self.root)
        self.assertEqual(rows, [dict(path="input.dll", bytes=11, sha256=P["sha"](self.source))])
        self.source.write_bytes(b"changed")
        self.assertNotEqual(rows, P["manifest"](self.root))

    def test_layout_rejects_same_count_replacement_and_duplicates(self):
        rows = [dict(path=f"file-{i}", bytes=1, sha256="a") for i in range(158)]
        P["check_layout"](rows, rows)
        for changed in [rows[:-1], rows + [rows[0]], rows[:-1] + [dict(path="replacement")]]:
            with self.assertRaises(RuntimeError):
                P["check_layout"](changed, rows)
        forbidden = copy.deepcopy(rows)
        forbidden[0]["path"] = "other/Qt6Pdf.dll"
        with self.assertRaises(RuntimeError):
            P["check_layout"](forbidden, forbidden)

    def test_output_must_be_new_absolute_external_and_disjoint(self):
        repo, prefix = self.root / "repo", self.root / "venv"
        good = self.root / "fresh"
        self.assertEqual(P["fresh_output"](good, repo, prefix), good)
        self.assertFalse(good.exists())
        for path in [Path("relative"), repo, repo / "dist", prefix / "dist", self.root]:
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                P["fresh_output"](path, repo, prefix)
        good.mkdir()
        with self.assertRaises(RuntimeError):
            P["fresh_output"](good, repo, prefix)

    def test_source_change_and_staging_guards(self):
        P["check_changes"](["packaging/windows/music-renamer.spec"], ["packaging/windows/bundle_policy.py"], "")
        for tracked, untracked, staged in [(["src/music_renamer_gui/app.py"], [], ""),
                                           ([], ["unexpected.txt"], ""), ([], [], "LICENSE")]:
            with self.assertRaises(RuntimeError):
                P["check_changes"](tracked, untracked, staged)

    def test_unexplained_retained_content_is_review_required(self):
        rows = [dict(path=f"file-{i}", bytes=1, sha256="same") for i in range(158)]
        reference = copy.deepcopy(rows)
        rows[0]["sha256"] = "changed"
        diff = P["compare_payload"](self.root, rows, reference)
        self.assertEqual(diff[0]["status"], "REVIEW_REQUIRED")

    def test_zip_container_change_only_when_all_members_match(self):
        path = self.root / "library.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("module.pyc", b"original")
        rows = [dict(path=f"unused-{i}", bytes=1, sha256="same") for i in range(157)]
        rows.append(dict(path="library.zip", bytes=1, sha256=P["sha"](path)))
        ref = copy.deepcopy(rows)
        ref[-1].update(sha256="old-container", zip_members={"module.pyc": hashlib.sha256(b"original").hexdigest()})
        self.assertEqual(P["compare_payload"](self.root, rows, ref)[0]["status"], "ZIP_CONTAINER_ONLY")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("module.pyc", b"changed code")
        self.assertEqual(P["compare_payload"](self.root, rows, ref)[0]["status"], "REVIEW_REQUIRED")

    def test_pe_certificate_changes_do_not_mask_image_changes(self):
        try:
            import pefile
        except ImportError:
            self.skipTest("pefile is pinned in the external build environment")
        # A real pinned build-input DLL is read only; all variants are disposable.
        import sys
        origin = Path(sys.base_prefix) / "DLLs/libffi-8.dll"
        if not origin.is_file():
            self.skipTest("Windows CPython build-input DLL unavailable")
        raw = bytearray(origin.read_bytes())
        pe = pefile.PE(data=raw, fast_load=True)
        security = pe.OPTIONAL_HEADER.DATA_DIRECTORY[4]
        if not security.Size:
            self.skipTest("Test input has no terminal certificate")
        path = self.root / "variant.dll"
        path.write_bytes(raw)
        expected = P["pe_image_digest"](path)
        raw.extend(b"eightbyt")
        struct.pack_into("<I", raw, security.get_file_offset() + 4, security.Size + 8)
        path.write_bytes(raw)
        self.assertEqual(P["pe_image_digest"](path), expected)
        raw[pe.sections[0].PointerToRawData] ^= 1
        path.write_bytes(raw)
        self.assertNotEqual(P["pe_image_digest"](path), expected)
        struct.pack_into("<I", raw, security.get_file_offset(), pe.sections[0].PointerToRawData)
        path.write_bytes(raw)
        with self.assertRaises(RuntimeError):
            P["pe_image_digest"](path)


class BuilderTerminalTests(unittest.TestCase):
    """Run real orchestration/terminal writes; never run Git/build/pip/GUI."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = Path(__file__).resolve().parents[1] / "packaging/windows/build_poc.py"
        spec = importlib.util.spec_from_file_location("terminal_test_builder", source)
        self.builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.builder)
        b = self.builder
        b.REPO = self.root / "fixture-checkout"
        b.HERE = b.REPO / "packaging/windows"
        b.HERE.mkdir(parents=True)
        self.output = self.root / "new-run"
        self.stderr, self.stdout = io.StringIO(), io.StringIO()
        b.sys = SimpleNamespace(prefix=str(self.root / "venv"), base_prefix=str(self.root / "python"),
            executable="MOCK-PYTHON", version_info=(3, 12, 14), version="3.12.14 fixture",
            argv=["builder", "--output-root", str(self.output)], stderr=self.stderr)
        b.platform = SimpleNamespace(machine=lambda: "AMD64")
        b.os = SimpleNamespace(name="nt", environ={"SystemRoot": str(self.root / "Windows")},
            pathsep=os.pathsep, fdopen=os.fdopen, fsync=os.fsync, replace=os.replace)
        self.fault = None
        self.events, self.commands = [], []
        self.original_write = b.write
        payload = b"MOCK ONLY - NOT EXECUTABLE"
        required = ["MusicRenamer.exe", "_internal/python312.dll", "_internal/PySide6/Qt6Core.dll",
                    "_internal/PySide6/Qt6Gui.dll", "_internal/PySide6/Qt6Widgets.dll",
                    "_internal/PySide6/plugins/platforms/qwindows.dll"]
        names = required + [f"_internal/fixture-{i}" for i in range(152)]
        self.reference = [dict(path=n, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest()) for n in names]
        self.payload = payload
        fixtures = {"requirements-build.txt": "fixture-dependency==1.0\n",
                    "entry.py": "pass\n", "runtime_diagnostics.py": "pass\n",
                    "music-renamer.spec": "pass\n",
                    "payload-reference.json": json.dumps(dict(files=self.reference))}
        for name, text in fixtures.items():
            (b.HERE / name).write_text(text, encoding="utf-8")
        b.POLICY = dict(b.POLICY, PACKAGING_INPUTS=tuple("packaging/windows/" + n for n in fixtures))
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for target in [
            patch("sys.argv", b.sys.argv),
            patch.object(b.shutil, "which", return_value="MOCK-GIT"),
            patch.object(b.subprocess, "check_output", side_effect=lambda command, **kw:
                "fixture-head\n" if "rev-parse" in command else ""),
            patch.object(b.subprocess, "run", side_effect=self.fake_process),
            patch("importlib.metadata.version", return_value="1.0"),
            patch("importlib.metadata.distributions", return_value=[SimpleNamespace(
                metadata={"Name": "fixture-dependency"}, version="1.0")]),
            patch.object(b, "write", side_effect=self.observed_write),
        ]:
            self.stack.enter_context(target)
        self.stack.enter_context(contextlib.redirect_stdout(self.stdout))

    def observed_write(self, path, value):
        self.events.append((path.name, value.get("status") if isinstance(value, dict) else None))
        if self.fault == "provenance-write" and path.name == "build-provenance.json" and value["status"] == "BUILD_PASS":
            raise OSError("original provenance write failure")
        if self.fault == "diagnostic-write" and path.name == "build-failure.json":
            raise OSError("secondary failure diagnostic error")
        self.original_write(path, value)
        if self.fault == "provenance-readback" and path.name == "build-provenance.json" and value["status"] == "BUILD_PASS":
            path.write_text('{"status":"STARTED"}', encoding="utf-8")

    def fake_process(self, command, **kwargs):
        self.commands.append(command)
        if "archive" in command:
            with tarfile.open(self.output / "source.tar", "w") as archive:
                content = b'[project]\nversion="0.5.0"\n'
                item = tarfile.TarInfo("pyproject.toml")
                item.size = len(content)
                archive.addfile(item, io.BytesIO(content))
        elif "build" in command and "-m" in command:
            wheel = self.output / "wheelhouse/fixture.whl"
            wheel.parent.mkdir()
            wheel.write_bytes(b"MOCK WHEEL - NOT INSTALLABLE")
        elif "PyInstaller" in command:
            if self.fault in {"pyinstaller", "diagnostic-write"}:
                return SimpleNamespace(returncode=9)
            bundle = self.output / "dist/MusicRenamer"
            for row in self.reference:
                dest = bundle / row["path"]
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(self.payload)
            toc = [(p.removeprefix("_internal/"), str(bundle / "MusicRenamer.exe"), "BINARY") for p in P["EXCLUDED"]]
            if self.fault == "exclusion":
                toc.pop()
            _, removed = P["filter_binaries"](toc)
            self.original_write(self.output / "evidence/exclusions.json", dict(count=len(removed), status="MOCK"))
            if self.fault == "hash":
                (bundle / "_internal/fixture-0").write_bytes(b"unexpected content")
            if self.fault == "manifest":
                self.builder.POLICY["manifest"] = lambda *args: (_ for _ in ()).throw(OSError("manifest read failure"))
        return SimpleNamespace(returncode=0)

    def assert_failed(self, phrase):
        self.assertEqual(self.builder.cli(), 1)
        evidence = self.output / "evidence"
        self.assertFalse((evidence / "build-result.json").exists())
        self.assertEqual(list(evidence.glob(".build-result-*.tmp")), [])
        self.assertIn(phrase, self.stderr.getvalue())
        failure = json.loads((evidence / "build-failure.json").read_text())
        self.assertEqual(failure["status"], "FAIL")
        self.assertIn(phrase, failure["error"])

    def test_success_provenance_and_manifest_complete_before_atomic_pass(self):
        original_replace = self.builder.os.replace
        def replace(temporary, destination):
            self.assertEqual(temporary.parent, destination.parent)
            self.assertFalse(destination.exists())
            evidence = destination.parent
            self.assertTrue((evidence / "bundle-manifest.json").is_file())
            self.assertEqual(json.loads((evidence / "build-provenance.json").read_text())["status"], "BUILD_PASS")
            self.assertEqual(json.loads(temporary.read_text())["status"], "PASS")
            self.events.append(("atomic-pass", "PASS"))
            original_replace(temporary, destination)
        self.builder.os.replace = replace
        self.assertEqual(self.builder.cli(), 0)
        self.assertEqual(self.events[-1], ("atomic-pass", "PASS"))
        evidence = self.output / "evidence"
        self.assertEqual(json.loads((evidence / "build-result.json").read_text())["status"], "PASS")
        self.assertFalse((evidence / "build-failure.json").exists())

    def test_provenance_write_failure_has_no_pass(self):
        self.fault = "provenance-write"
        self.assert_failed("original provenance write failure")
        self.assertEqual(json.loads((self.output / "evidence/build-provenance.json").read_text())["status"], "STARTED")

    def test_provenance_readback_mismatch_has_no_pass(self):
        self.fault = "provenance-readback"
        self.assert_failed("Final provenance readback mismatch")

    def test_pass_atomic_rename_failure_has_no_partial_pass(self):
        self.builder.os.replace = lambda *args: (_ for _ in ()).throw(OSError("original atomic rename failure"))
        self.assert_failed("original atomic rename failure")

    def test_partial_temporary_json_write_failure_is_not_published(self):
        def partial(value, stream, **kwargs):
            stream.write('{"status": "PASS"')
            raise OSError("original temporary write failure")
        with patch.object(self.builder.json, "dump", side_effect=partial):
            self.assert_failed("original temporary write failure")

    def test_pass_fsync_failure_is_not_published(self):
        self.builder.os.fsync = lambda *args: (_ for _ in ()).throw(OSError("original fsync failure"))
        self.assert_failed("original fsync failure")

    def test_reusing_successful_output_is_rejected_without_touching_old_evidence(self):
        self.assertEqual(self.builder.cli(), 0)
        before = P["manifest"](self.output)
        commands = len(self.commands)
        self.assertEqual(self.builder.cli(), 1)
        self.assertEqual(len(self.commands), commands)
        self.assertEqual(P["manifest"](self.output), before)
        self.assertIn("must not already exist", self.stderr.getvalue())

    def test_atomic_publisher_refuses_existing_success_record(self):
        path = self.root / "build-result.json"
        path.write_bytes(b"old success evidence")
        with self.assertRaisesRegex(RuntimeError, "existing build result"):
            self.builder.publish_pass(path, dict(status="PASS"))
        self.assertEqual(path.read_bytes(), b"old success evidence")

    def test_pyinstaller_failure_has_no_pass(self):
        self.fault = "pyinstaller"
        self.assert_failed("pyinstaller failed (9)")

    def test_exclusion_failure_has_no_pass(self):
        self.fault = "exclusion"
        self.assert_failed("Missing expected exclusions")

    def test_manifest_failure_has_no_pass(self):
        self.fault = "manifest"
        self.assert_failed("manifest read failure")

    def test_hash_failure_has_no_pass(self):
        self.fault = "hash"
        self.assert_failed("Unexplained retained-file drift")

    def test_failure_diagnostic_write_does_not_hide_original_failure(self):
        self.fault = "diagnostic-write"
        self.assertEqual(self.builder.cli(), 1)
        self.assertIn("pyinstaller failed (9)", self.stderr.getvalue())
        self.assertIn("secondary failure diagnostic error", self.stderr.getvalue())
        self.assertFalse((self.output / "evidence/build-result.json").exists())


if __name__ == "__main__":
    unittest.main()
