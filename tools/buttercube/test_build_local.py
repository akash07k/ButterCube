import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import build_local
from release import MAX_VERSION_CODE, VERSION_BASE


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
                 patch.dict(os.environ, {"JAVA_HOME": str(java), "ANDROID_HOME": str(sdk)}), \
                 patch("builtins.input", side_effect=["1", str(VERSION_BASE + 1), "", ""]), \
                 patch.object(build_local.getpass, "getpass", side_effect=["app", "upload"]) as passwords, \
                 patch.object(build_local, "certificate", return_value="cert"), \
                 patch.object(build_local, "snapshot"), patch.object(build_local, "prepare"), \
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
                build_local.snapshot(root, dest)
            self.assertEqual("local", (dest / "new.txt").read_text(encoding="utf-8"))
            self.assertFalse((dest / "SigningKeys").exists())
            self.assertIn("a" * 40, (dest / "version.gradle").read_text(encoding="utf-8"))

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
                         "build/outputs/apk/phonePlay/debug/app.apk",
                         "addon/build/outputs/apk/debug/addon.apk"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()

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
                self.assertEqual(3, len(build_local.verify_artifacts(
                    root, {}, Path("tools"), Path("jdk"), app_cert, upload_cert, code)))
                with self.assertRaisesRegex(ValueError, "APK signing certificate"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 "c" * 64, upload_cert, code)
                with self.assertRaisesRegex(ValueError, "Bundle signing certificate"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 app_cert, "c" * 64, code)
                with self.assertRaisesRegex(ValueError, "package or version"):
                    build_local.verify_artifacts(root, {}, Path("tools"), Path("jdk"),
                                                 app_cert, upload_cert, code + 1)


if __name__ == "__main__":
    unittest.main()
