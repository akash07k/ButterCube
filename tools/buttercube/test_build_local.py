import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import build_local
from release import MAX_VERSION_CODE, VERSION_BASE
from verify_abis import verify_arm64


class LocalBuildTest(unittest.TestCase):
    def test_tool_output_is_decoded_as_utf8(self):
        command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(bytes([0xe2, 0x81, 0x82]))"]
        self.assertEqual("\u2042", build_local.output(command, os.environ))

    def test_version_code_limits(self):
        self.assertEqual(VERSION_BASE + 1, build_local.version_code(str(VERSION_BASE + 1)))
        self.assertEqual(MAX_VERSION_CODE, build_local.version_code(str(MAX_VERSION_CODE)))
        for value in ("", "-1", "abc", str(VERSION_BASE), str(MAX_VERSION_CODE + 1)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                build_local.version_code(value)

    def test_version_prompt_retries_invalid_and_existing_codes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "build" / "buttercube-local" / str(VERSION_BASE + 1)).mkdir(parents=True)
            with patch("builtins.input", side_effect=["1", str(VERSION_BASE + 1), str(VERSION_BASE + 2)]):
                code, destination = build_local.prompt_version(root)
            self.assertEqual(VERSION_BASE + 2, code)
            self.assertEqual(root / "build" / "buttercube-local" / str(code), destination)

    def test_build_reaches_password_prompts_after_invalid_version(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            java = root / "jdk"
            sdk = root / "sdk"
            for path in (java / "bin" / "java.exe", java / "bin" / "keytool.exe",
                         java / "bin" / "jarsigner.exe", sdk / "build-tools" / "1" / "aapt.exe",
                         sdk / "build-tools" / "1" / "lib" / "apksigner.jar",
                         root / "SigningKeys" / "app-signing.p12", root / "SigningKeys" / "upload.p12"):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            artifacts = [root / name for name in ("app.apk", "app.aab", "addon.apk")]
            for artifact in artifacts:
                artifact.touch()
            with patch.object(build_local, "ROOT", root), \
                 patch.object(build_local, "cache_directory", return_value=root / "cache"), \
                 patch.dict(os.environ, {"JAVA_HOME": str(java), "ANDROID_HOME": str(sdk)}), \
                 patch("builtins.input", side_effect=["1", str(VERSION_BASE + 1), "", ""]), \
                 patch.object(build_local.getpass, "getpass", side_effect=["app", "upload"]) as passwords, \
                 patch.object(build_local, "certificate", return_value="cert"), \
                 patch.object(build_local, "snapshot"), patch.object(build_local, "prepared_workspace"), \
                 patch.object(build_local, "run_gradle"), \
                 patch.object(build_local, "verify_artifacts", return_value=artifacts):
                build_local.main()
            self.assertEqual(2, passwords.call_count)
            self.assertTrue((root / "build" / "buttercube-local" / str(VERSION_BASE + 1)
                             / "buttercube.aab").exists())

    def test_snapshot_includes_local_files_but_not_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            root, dest = Path(temp) / "root", Path(temp) / "copy"
            root.mkdir()
            dest.mkdir()
            (root / "version.gradle").write_text(
                "def commitHash = gitOutput(['rev-parse', 'HEAD'])", encoding="utf-8")
            (root / "new.txt").write_text("local", encoding="utf-8")
            (root / "SigningKeys").mkdir()
            (root / "SigningKeys" / "app-signing.p12").write_text("secret", encoding="utf-8")
            result = [
                SimpleNamespace(stdout=b"version.gradle\0new.txt\0SigningKeys/app-signing.p12\0"),
                SimpleNamespace(stdout="a" * 40),
            ]
            with patch.object(build_local.subprocess, "run", side_effect=result):
                fingerprints = build_local.snapshot(root, dest)
            self.assertEqual("local", (dest / "new.txt").read_text(encoding="utf-8"))
            self.assertFalse((dest / "SigningKeys").exists())
            self.assertIn("a" * 40, (dest / "version.gradle").read_text(encoding="utf-8"))
            self.assertEqual(
                {str(path.relative_to(dest)): hashlib.sha256(path.read_bytes()).hexdigest()
                 for path in dest.rglob("*") if path.is_file()},
                fingerprints,
            )

    def test_incremental_snapshot_preserves_build_outputs_and_removes_deleted_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            (source / "source.txt").write_text("first", encoding="utf-8")
            work = build_local.sync_snapshot(source, cache)
            target = work / "source.txt"
            os.utime(target, ns=(1_000_000_000, 1_000_000_000))
            generated = work / "build" / "generated"
            generated.parent.mkdir()
            generated.write_text("cached", encoding="utf-8")
            build_local.sync_snapshot(source, cache)
            self.assertEqual(1_000_000_000, target.stat().st_mtime_ns)
            (source / "source.txt").write_text("second", encoding="utf-8")
            build_local.sync_snapshot(source, cache)
            self.assertEqual("second", target.read_text(encoding="utf-8"))
            (source / "source.txt").unlink()
            build_local.sync_snapshot(source, cache)
            self.assertFalse(target.exists())
            self.assertEqual("cached", generated.read_text(encoding="utf-8"))

    def test_changed_source_with_preserved_timestamp_invalidates_gradle_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            file = source / "source.txt"
            file.write_text("first", encoding="utf-8")
            work = build_local.sync_snapshot(source, cache)
            old_mtime = (work / "source.txt").stat().st_mtime_ns
            file.write_text("other", encoding="utf-8")
            os.utime(file, ns=(old_mtime, old_mtime))
            build_local.sync_snapshot(source, cache, changed={"source.txt"})
            self.assertEqual("other", (work / "source.txt").read_text(encoding="utf-8"))
            self.assertNotEqual(old_mtime, (work / "source.txt").stat().st_mtime_ns)

    def test_initial_workspace_adopts_prepared_snapshot(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            (source / "source.txt").write_text("prepared", encoding="utf-8")
            work = build_local.sync_snapshot(source, cache, adopt=True)
            self.assertFalse(source.exists())
            self.assertEqual("prepared", (work / "source.txt").read_text(encoding="utf-8"))
            self.assertTrue((cache / "source-files.json").exists())

    def test_incremental_snapshot_rejects_unsafe_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            outside = root / "outside"
            outside.write_text("keep", encoding="utf-8")
            (cache / "source-files.json").write_text('["../outside"]', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Invalid build cache path"):
                build_local.sync_snapshot(source, cache)
            self.assertEqual("keep", outside.read_text(encoding="utf-8"))

    def test_prepared_workspace_reuses_only_identical_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            tool = source / "tools" / "buttercube" / "prepare.py"
            tool.parent.mkdir(parents=True)
            tool.write_text("preparer", encoding="utf-8")
            file = source / "input.txt"
            file.write_text("first", encoding="utf-8")
            with patch.object(build_local, "prepare") as prepare:
                work = build_local.prepared_workspace(source, cache)
                build_local.prepared_workspace(source, cache)
                self.assertEqual(1, prepare.call_count)
                stat = file.stat()
                file.write_text("other", encoding="utf-8")
                os.utime(file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                build_local.prepared_workspace(source, cache)
                self.assertEqual(2, prepare.call_count)
                self.assertEqual("other", (work / "input.txt").read_text(encoding="utf-8"))
                (work / "input.txt").unlink()
                build_local.prepared_workspace(source, cache)
                self.assertEqual(3, prepare.call_count)
                self.assertEqual("other", (work / "input.txt").read_text(encoding="utf-8"))

    def test_prepared_workspace_uses_snapshot_fingerprints(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            tool = source / "tools" / "buttercube" / "prepare.py"
            tool.parent.mkdir(parents=True)
            tool.write_text("preparer", encoding="utf-8")
            file = source / "input.txt"
            file.write_text("first", encoding="utf-8")

            def fingerprints():
                return {str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in source.rglob("*") if path.is_file()}

            with patch.object(build_local, "prepare") as prepare:
                work = build_local.prepared_workspace(source, cache, fingerprints=fingerprints())
                build_local.prepared_workspace(source, cache, fingerprints=fingerprints())
                self.assertEqual(1, prepare.call_count)
                file.write_text("other", encoding="utf-8")
                build_local.prepared_workspace(source, cache, fingerprints=fingerprints())
                self.assertEqual(2, prepare.call_count)
                self.assertEqual("other", (work / "input.txt").read_text(encoding="utf-8"))

    def test_interrupted_workspace_sync_invalidates_fingerprint(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, cache = root / "source", root / "cache"
            source.mkdir()
            cache.mkdir()
            tool = source / "tools" / "buttercube" / "prepare.py"
            tool.parent.mkdir(parents=True)
            tool.write_text("preparer", encoding="utf-8")
            file = source / "input.txt"
            file.write_text("first", encoding="utf-8")
            with patch.object(build_local, "prepare"):
                work = build_local.prepared_workspace(source, cache)
                file.write_text("other", encoding="utf-8")
                with patch.object(build_local, "sync_snapshot", side_effect=OSError("interrupted")):
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        build_local.prepared_workspace(source, cache)
                file.write_text("first", encoding="utf-8")
                with patch.object(build_local, "sync_snapshot", wraps=build_local.sync_snapshot) as sync:
                    build_local.prepared_workspace(source, cache)
                    self.assertEqual(1, sync.call_count)
                self.assertEqual("first", (work / "input.txt").read_text(encoding="utf-8"))

    def test_cache_lock_rejects_concurrent_build(self):
        with tempfile.TemporaryDirectory() as temp:
            cache = Path(temp) / "cache"
            with build_local.locked_cache(cache):
                with self.assertRaisesRegex(ValueError, "Another build"):
                    with build_local.locked_cache(cache):
                        pass
            with build_local.locked_cache(cache):
                pass

    def test_gradle_uses_upload_key_then_app_key(self):
        app = (Path("app.p12"), "app-alias", "app-password")
        upload = (Path("upload.p12"), "upload-alias", "upload-password")
        with patch.object(build_local.subprocess, "run") as run:
            build_local.run_gradle(Path("copy"), {"JAVA_HOME": "jdk"}, app, upload, VERSION_BASE + 8)
        first, second = run.call_args_list
        self.assertIn(":bundlePhonePlayDebug", first.args[0])
        self.assertEqual("upload.p12", first.kwargs["env"]["BUTTERCUBE_UPLOAD_KEYSTORE"])
        self.assertEqual("upload-password", first.kwargs["env"]["SANDFLY_KEY_PASSWORD"])
        self.assertIn(":assemblePhonePlayDebug", second.args[0])
        self.assertIn(":addon:assembleDebug", second.args[0])
        self.assertEqual("app.p12", second.kwargs["env"]["BUTTERCUBE_UPLOAD_KEYSTORE"])
        self.assertEqual("app-alias", second.kwargs["env"]["BUTTERCUBE_APP_KEY_ALIAS"])
        self.assertEqual("8", second.kwargs["env"]["BUTTERCUBE_BUILD_NUMBER"])

    def test_artifacts_must_use_the_expected_keys_and_package(self):
        app_cert, upload_cert = "a" * 64, "b" * 64
        code = VERSION_BASE + 1
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("build/outputs/bundle/phonePlayDebug/app.aab",
                         "build/outputs/apk/phonePlay/debug/app-phone-play-debug.apk",
                         "build/outputs/apk/phonePlay/debug/app-phone-play-x86_64-debug.apk",
                         "addon/build/outputs/apk/debug/addon.apk"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with ZipFile(path, "w") as archive:
                    prefix = "base/lib" if path.suffix == ".aab" else "lib"
                    archive.writestr(f"{prefix}/arm64-v8a/example.so", b"test")

            def responses(command, env):
                if "apksigner.jar" in str(command):
                    return f"Signer #1 certificate SHA-256 digest: {app_cert}\n"
                if "aapt.exe" in str(command):
                    package = build_local.APP_ID + (".addon" if "addon.apk" in command[-1] else "")
                    return f"package: name='{package}' versionCode='{code}'\napplication-label:'ButterCube'"
                if "jarsigner.exe" in str(command):
                    return "jar verified."
                return f"SHA256: {upload_cert}"

            with patch.object(build_local, "output", side_effect=responses):
                artifacts = build_local.verify_artifacts(
                    root, {}, Path("tools"), Path("jdk"), app_cert, upload_cert, code)
                self.assertEqual("app-phone-play-debug.apk", artifacts[0].name)
                with self.assertRaisesRegex(ValueError, "APK signing certificate"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 "c" * 64, upload_cert, code)
                with self.assertRaisesRegex(ValueError, "Bundle signing certificate"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 app_cert, "c" * 64, code)
                with self.assertRaisesRegex(ValueError, "package or version"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 app_cert, upload_cert, code + 1)
                artifacts[0].unlink()
                with self.assertRaisesRegex(ValueError, r"Expected exactly one \*-phone-play-debug\.apk"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 app_cert, upload_cert, code)

    def test_artifacts_reject_missing_or_other_native_architectures(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "app.aab"
            for entries, succeeds in (
                (["base/lib/arm64-v8a/a.so"], True),
                (["base/lib/arm64-v8a/a.so", "feature/lib/x86_64/b.so"], False),
                ([], False),
            ):
                with self.subTest(entries=entries):
                    with ZipFile(path, "w") as archive:
                        for entry in entries:
                            archive.writestr(entry, b"test")
                    if succeeds:
                        verify_arm64(path, bundle=True)
                    else:
                        with self.assertRaisesRegex(ValueError, "expected only arm64-v8a"):
                            verify_arm64(path, bundle=True)
            with ZipFile(path, "w") as archive:
                archive.writestr("lib/arm64-v8a/a.so", b"test")
                archive.writestr("lib/x86/b.so", b"test")
            with self.assertRaisesRegex(ValueError, "expected only arm64-v8a"):
                verify_arm64(path)


if __name__ == "__main__":
    unittest.main()
