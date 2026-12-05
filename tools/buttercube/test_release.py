import os
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from release import MAX_VERSION_CODE, VERSION_BASE, counter_body, next_version, release_complete, version_name


class ReleaseTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("bash"), "bash is required")
    def test_workflow_selects_one_arm64_play_apk(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        script = workflow.split("      - name: Verify and collect artifacts\n", 1)[1].split(
            "        run: |\n", 1)[1].split("          python3 tools/buttercube/verify_abis.py", 1)[0]
        script = textwrap.dedent(script) + '\nprintf "%s\\n" "${app_apks[0]}"\n'
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for name in ("build/outputs/bundle/phonePlayDebug/app.aab",
                         "addon/build/outputs/apk/debug/addon.apk",
                         "build/outputs/apk/phonePlay/debug/app-phone-play-debug.apk",
                         "build/outputs/apk/phonePlay/debug/app-x86_64-debug.apk"):
                artifact = path / name
                artifact.parent.mkdir(parents=True, exist_ok=True)
                artifact.touch()
            result = subprocess.run(["bash", "-c", script], cwd=path, capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertTrue(result.stdout.strip().endswith("app-phone-play-debug.apk"))
            (path / "build/outputs/apk/phonePlay/debug/app-phone-play-debug.apk").unlink()
            result = subprocess.run(["bash", "-c", script], cwd=path, capture_output=True, text=True)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("arm64-v8a Play APK", result.stderr)

    @unittest.skipUnless(shutil.which("bash"), "bash is required")
    def test_workflow_reserves_version_before_build(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        script = workflow.split("      - name: Reserve version\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        script = textwrap.dedent(script)
        mocks = """
if command -v cygpath >/dev/null; then
  RUNNER_TEMP=$(cygpath -u "$RUNNER_TEMP")
  GITHUB_OUTPUT=$(cygpath -u "$GITHUB_OUTPUT")
fi
python3() { "$PYTHON_EXE" "$@"; }
gh() {
  if [ "$1" = api ] && [ "$2" = --paginate ]; then
    printf '%s' "$RELEASES"
  else
    printf '%s\\n' "$*" >> "$RUNNER_TEMP/requests"
    if [ "$FAIL_RESERVE" = true ]; then return 1; fi
    if [ "$3" = POST ]; then printf '456\\n'; fi
  fi
}
curl() {
  case "$*" in
    *"-X DELETE"*) return 0 ;;
    *"-X POST"*) printf '{"id":"edit"}' ;;
    */bundles*) printf '{"bundles":[{"versionCode":101009010}]}' ;;
    */apks*) printf '{"apks":[{"versionCode":101009005}]}' ;;
    *) return 1 ;;
  esac
}
"""
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": "version: 101009001\nbuttercube: 1.0.2"}
        addon = {"body": "build: 1009000\n",
                 "assets": [{"name": "buttercube-addon-101009000.apk"}]}
        cases = [
            (False, True, False, counter, "releases/123", 101009011, "1.0.3"),
            (False, True, True, counter, "releases/123", 101009011, "1.0.3"),
            (True, True, False, None, "tag_name=buttercube-version-counter", 101009001, "1.0.0"),
            (True, False, False, None, "tag_name=buttercube-version-counter", VERSION_BASE + 1, "1.0.0"),
        ]
        for bootstrap, exists, fail, current, expected, code, version in cases:
            with self.subTest(bootstrap=bootstrap, exists=exists, fail=fail), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
                (path / "releases.json").write_text(
                    json.dumps([[current] if current else []]), encoding="utf-8")
                if exists:
                    (path / "addon-release.json").write_text(json.dumps(addon), encoding="utf-8")
                output = path / "output"
                env = {**os.environ, "PYTHON_EXE": sys.executable, "RUNNER_TEMP": temp,
                       "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "owner/repo",
                       "ACCESS_TOKEN": "test", "APP_ID": "example",
                       "BOOTSTRAP": str(bootstrap).lower(), "RELEASE_EXISTS": str(exists).lower(),
                       "RELEASES": json.dumps([[current] if current else []]),
                       "FAIL_RESERVE": str(fail).lower()}
                result = subprocess.run(["bash", "-c", mocks + script], cwd=root, env=env,
                                        capture_output=True, text=True)
                self.assertEqual(fail, result.returncode != 0, result.stderr)
                self.assertIn(expected, (path / "requests").read_text(encoding="utf-8"))
                self.assertIn(f"buttercube: {version}", (path / "counter-body.txt").read_text(encoding="utf-8"))
                if fail:
                    self.assertFalse(output.exists())
                else:
                    name = version_name((root / "version.gradle").read_text(encoding="utf-8"), version)
                    counter_id = 123 if current else 456
                    self.assertEqual(f"build={code - VERSION_BASE}\ncode={code}\n"
                                     f"buttercube={version}\nname={name}\ncounter_id={counter_id}\n",
                                     output.read_text(encoding="utf-8"))

    def test_workflow_records_play_completion_without_publishing_addon(self):
        workflow = (Path(__file__).resolve().parents[2] /
                    ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        upload = workflow.index("      - name: Upload to closed testing")
        record = workflow.index("      - name: Record completed Play release")
        self.assertLess(upload, record)
        self.assertIn("steps.play.outputs.upload == 'true'", workflow[record:])
        self.assertNotIn("gh release upload", workflow)
        self.assertNotIn("gh release delete-asset", workflow)

    @unittest.skipUnless(shutil.which("bash"), "bash is required")
    def test_workflow_skips_only_a_completed_non_bootstrap_release(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        script = workflow.split("      - name: Check last completed release\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        mocks = """
if command -v cygpath >/dev/null; then
  RUNNER_TEMP=$(cygpath -u "$RUNNER_TEMP")
  GITHUB_OUTPUT=$(cygpath -u "$GITHUB_OUTPUT")
fi
python3() { "$PYTHON_EXE" "$@"; }
gh() { cat "$RUNNER_TEMP/release-source.json"; }
curl() { printf '404'; }
"""
        upstream, main = "a" * 40, "b" * 40
        counter = {"name": "ButterCube version counter", "tag_name": "untagged-abc",
                   "draft": True, "id": 10,
                   "body": f"version: 100000001\nbuttercube: 1.0.0\n"
                           f"completed-upstream: {upstream}\ncompleted-main: {main}"}
        cases = [(False, main, "needed=false\n"),
                 (False, "c" * 40, "exists=false\nneeded=true\n"),
                 (True, main, "exists=false\nneeded=true\n")]
        for bootstrap, current, expected in cases:
            with self.subTest(bootstrap=bootstrap, main=current), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
                (path / "release-source.json").write_text(json.dumps([[counter]]), encoding="utf-8")
                output = path / "output"
                env = {**os.environ, "PYTHON_EXE": sys.executable, "RUNNER_TEMP": temp,
                       "GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "owner/repo",
                       "GITHUB_API_URL": "https://example.test", "GH_TOKEN": "test",
                       "ADDON_RELEASE": "buttercube-addon", "BOOTSTRAP": str(bootstrap).lower(),
                       "UPSTREAM_SHA": upstream, "MAIN_SHA": current}
                result = subprocess.run(["bash", "-c", mocks + textwrap.dedent(script)],
                                        cwd=root, env=env, capture_output=True, text=True)
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(expected, output.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("bash"), "bash is required")
    def test_workflow_records_only_the_reserved_version_after_upload(self):
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        script = workflow.split("      - name: Record completed Play release\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        mocks = """
if command -v cygpath >/dev/null; then RUNNER_TEMP=$(cygpath -u "$RUNNER_TEMP"); fi
python3() { "$PYTHON_EXE" "$@"; }
gh() {
  if [ "$2" = --method ]; then
    cp "$RUNNER_TEMP/completed-body.txt" "$RUNNER_TEMP/patched.txt"
  else
    cat "$RUNNER_TEMP/counter-source.json"
  fi
}
"""
        counter = {"name": "ButterCube version counter", "tag_name": "untagged-abc",
                   "draft": True, "id": 10, "body": "version: 100000001\nbuttercube: 1.0.0"}
        for code in (100000001, 100000002):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
                (path / "counter-source.json").write_text(json.dumps(counter), encoding="utf-8")
                env = {**os.environ, "PYTHON_EXE": sys.executable, "RUNNER_TEMP": temp,
                       "GITHUB_REPOSITORY": "owner/repo", "COUNTER_ID": "10",
                       "VERSION_CODE": str(code), "UPSTREAM_SHA": "a" * 40,
                       "MAIN_SHA": "b" * 40}
                result = subprocess.run(["bash", "-c", mocks + textwrap.dedent(script)],
                                        cwd=root, env=env, capture_output=True, text=True)
                patched = path / "patched.txt"
                if code == 100000001:
                    self.assertEqual(0, result.returncode, result.stderr)
                    self.assertTrue(release_complete(
                        [[{**counter, "body": patched.read_text(encoding="utf-8")}]],
                        "a" * 40, "b" * 40))
                else:
                    self.assertNotEqual(0, result.returncode)
                    self.assertFalse(patched.exists())

    def test_allocate_after_existing_release_manual_upload_and_reservation(self):
        addon = {"body": "build: 1009000\n",
                 "assets": [{"name": "buttercube-addon-101009000.apk"}]}
        self.assertEqual((101009001, None, "1.0.0"), next_version([[]], addon, {}, {}))
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": "version: 101009001"}
        self.assertEqual((101009002, 123, "1.0.0"), next_version([[counter]], addon, {}, {}))
        self.assertEqual((101009010, 123, "1.0.0"), next_version(
            [[counter]], addon, {"bundles": [{"versionCode": 101009009}]}, {}))
        self.assertEqual((101009011, 123, "1.0.0"), next_version(
            [[counter]], addon, {}, {"apks": [{"versionCode": 101009010}]}))
        self.assertEqual((VERSION_BASE + 1, None, "1.0.0"), next_version(
            [[]], None, {"bundles": [{"versionCode": 1}]}, {}))
        self.assertEqual((VERSION_BASE + 1, None, "1.0.0"), next_version([[]], None, None, None))

    def test_version_name_continues_across_upstream_versions_and_recovery(self):
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": "version: 101009001\nbuttercube: 1.0.2"}
        addon = {"body": "build: 1009000\nbuttercube: 1.0.4\n", "assets": []}
        _, _, suffix = next_version([[counter]], addon, {}, {})
        self.assertEqual("1.0.5", suffix)
        self.assertEqual("27.0.1.0.5", version_name('    sandflyVersion = "27.0"\n', suffix))
        self.assertEqual("27.1.1.0.5", version_name('    sandflyVersion = "27.1"\n', suffix))
        with self.assertRaisesRegex(ValueError, "upstream version"):
            version_name('sandflyVersion = getVersion()', suffix)
        with self.assertRaisesRegex(ValueError, "ButterCube version"):
            next_version([[]], {**addon, "body": addon["body"] + "buttercube: invalid\n"}, {}, {})

    def test_invalid_counter_or_exhaustion_fails_closed(self):
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": f"version: {MAX_VERSION_CODE}"}
        with self.assertRaisesRegex(ValueError, "exhausted"):
            next_version([[counter]], None, {}, {})
        for invalid in ({**counter, "body": "invalid"}, {**counter, "draft": False},
                        {**counter, "body": f"version: {VERSION_BASE}"},
                        {**counter, "body": "version: 100000001\nbuttercube: 1.0.bad"}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "counter"):
                next_version([[invalid]], None, {}, {})
        with self.assertRaisesRegex(ValueError, "previous add-on"):
            next_version([[]], {"body": "", "assets": []}, {}, {})

    def test_existing_untagged_drafts_reserve_the_highest_version(self):
        older = {"name": "ButterCube version counter", "tag_name": "untagged-abc",
                 "draft": True, "id": 10, "body": "version: 101009014\nbuttercube: 1.0.8"}
        newer = {**older, "tag_name": "untagged-def", "id": 11,
                 "body": "version: 101009015\nbuttercube: 1.0.9"}
        self.assertEqual((101009016, 11, "1.0.10"), next_version([[newer], [older]], None, {}, {}))
        with self.assertRaisesRegex(ValueError, "counter"):
            next_version([[newer, {**older, "body": "broken"}]], None, {}, {})

    def test_completion_tracks_successful_sources_and_survives_reservation(self):
        upstream, main = "a" * 40, "b" * 40
        counter = {"name": "ButterCube version counter", "tag_name": "untagged-abc",
                   "draft": True, "id": 10,
                   "body": f"version: 100000001\nbuttercube: 1.0.0\n"
                           f"completed-upstream: {upstream}\ncompleted-main: {main}"}
        self.assertTrue(release_complete([[counter]], upstream, main))
        self.assertFalse(release_complete([[counter]], "c" * 40, main))
        self.assertFalse(release_complete([[counter]], upstream, "c" * 40))
        self.assertFalse(release_complete([[]], upstream, main))
        reserved = {**counter, "body": counter_body(100000002, "1.0.1", counter)}
        self.assertTrue(release_complete([[reserved]], upstream, main))
        self.assertEqual((100000003, 10, "1.0.2"), next_version([[reserved]], None, {}, {}))

    def test_mark_rejects_changed_reservation(self):
        root = Path(__file__).resolve().parents[2]
        counter = {"name": "ButterCube version counter", "tag_name": "untagged-abc",
                   "draft": True, "id": 10, "body": "version: 100000001\nbuttercube: 1.0.0"}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "counter.json"
            path.write_text(json.dumps(counter), encoding="utf-8")
            args = [sys.executable, str(root / "tools" / "buttercube" / "release.py"),
                    "mark", str(path)]
            good = subprocess.run(args + ["100000001", "a" * 40, "b" * 40],
                                  capture_output=True, text=True)
            self.assertEqual(0, good.returncode, good.stderr)
            self.assertTrue(release_complete([[{**counter, "body": good.stdout}]],
                                             "a" * 40, "b" * 40))
            for code, upstream in (("100000002", "a" * 40), ("100000001", "invalid")):
                result = subprocess.run(args + [code, upstream, "b" * 40],
                                        capture_output=True, text=True)
                self.assertNotEqual(0, result.returncode)


if __name__ == "__main__":
    unittest.main()
