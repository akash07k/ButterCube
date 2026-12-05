import os
import json
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from release import MAX_VERSION_CODE, VERSION_BASE, next_version, obsolete_assets, release_complete


class ReleaseTest(unittest.TestCase):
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
                   "id": 123, "body": "version: 101009001"}
        addon = {"body": "build: 1009000\n",
                 "assets": [{"name": "buttercube-addon-101009000.apk"}]}
        cases = [
            (False, True, False, counter, "releases/123", 101009011),
            (False, True, True, counter, "releases/123", 101009011),
            (True, True, False, None, "tag_name=buttercube-version-counter", 101009001),
            (True, False, False, None, "tag_name=buttercube-version-counter", VERSION_BASE + 1),
        ]
        for bootstrap, exists, fail, current, expected, code in cases:
            with self.subTest(bootstrap=bootstrap, exists=exists, fail=fail), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)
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
                if fail:
                    self.assertFalse(output.exists())
                else:
                    self.assertEqual(f"build={code - VERSION_BASE}\ncode={code}\n",
                                     output.read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("bash"), "bash is required")
    def test_release_notes_change_only_after_cleanup_succeeds(self):
        workflow = (Path(__file__).resolve().parents[2] /
                    ".github" / "workflows" / "buttercube.yml").read_text(encoding="utf-8")
        script = workflow.split("      - name: Publish add-on\n", 1)[1].split(
            "        run: |\n", 1)[1].split("\n      - ", 1)[0]
        script = textwrap.dedent(script)
        mocks = """
gh() {
  printf '%s\\n' "$2" >> "$RUNNER_TEMP/calls"
  if [ "$2" = delete-asset ] && [ "$FAIL_CLEANUP" = true ]; then return 1; fi
}
python3() { printf '%s\\n' buttercube-addon-100000001.apk; }
"""
        for fail in (True, False):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as temp:
                env = {**os.environ, "RUNNER_TEMP": temp, "RELEASE_EXISTS": "true",
                       "ADDON_RELEASE": "buttercube-addon", "UPSTREAM_SHA": "sha",
                       "BUILD_NUMBER": "2", "VERSION_CODE": "100000002",
                       "MAIN_SHA": "main", "FAIL_CLEANUP": str(fail).lower()}
                result = subprocess.run(["bash", "-c", mocks + script], env=env,
                                        capture_output=True, text=True)
                calls = (Path(temp) / "calls").read_text(encoding="utf-8").splitlines()
                self.assertEqual(["upload", "delete-asset"] + ([] if fail else ["edit"]), calls)
                self.assertEqual(fail, result.returncode != 0, result.stderr)

    def test_allocate_after_existing_release_manual_upload_and_reservation(self):
        addon = {"body": "build: 1009000\n",
                 "assets": [{"name": "buttercube-addon-101009000.apk"}]}
        self.assertEqual((101009001, None), next_version([[]], addon, {}, {}))
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": "version: 101009001"}
        self.assertEqual((101009002, 123), next_version([[counter]], addon, {}, {}))
        self.assertEqual((101009010, 123), next_version(
            [[counter]], addon, {"bundles": [{"versionCode": 101009009}]}, {}))
        self.assertEqual((101009011, 123), next_version(
            [[counter]], addon, {}, {"apks": [{"versionCode": 101009010}]}))
        self.assertEqual((VERSION_BASE + 1, None), next_version(
            [[]], None, {"bundles": [{"versionCode": 1}]}, {}))
        self.assertEqual((VERSION_BASE + 1, None), next_version([[]], None, None, None))

    def test_invalid_counter_or_exhaustion_fails_closed(self):
        counter = {"tag_name": "buttercube-version-counter", "draft": True,
                   "id": 123, "body": f"version: {MAX_VERSION_CODE}"}
        with self.assertRaisesRegex(ValueError, "exhausted"):
            next_version([[counter]], None, {}, {})
        for invalid in ({**counter, "body": "invalid"}, {**counter, "draft": False},
                        {**counter, "body": f"version: {VERSION_BASE}"}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "counter"):
                next_version([[invalid]], None, {}, {})
        with self.assertRaisesRegex(ValueError, "Multiple"):
            next_version([[counter], [counter]], None, {}, {})
        with self.assertRaisesRegex(ValueError, "previous add-on"):
            next_version([[]], {"body": "", "assets": []}, {}, {})

    def test_release_requires_matching_sources_and_uploaded_versioned_asset(self):
        build = 1_009_000
        current = f"buttercube-addon-{VERSION_BASE + build}.apk"
        release = {
            "body": f"build: {build}\nupstream: sha\nmain: hash\n",
            "assets": [{"name": current, "state": "uploaded"}],
        }
        self.assertTrue(release_complete(release, "sha", "hash"))
        self.assertFalse(release_complete(release, "other", "hash"))
        self.assertFalse(release_complete(release, "sha", "other"))
        self.assertFalse(release_complete(
            {**release, "body": release["body"].replace("main: hash", "config: hash")},
            "sha", "hash"))
        self.assertFalse(release_complete({**release, "draft": True}, "sha", "hash"))
        self.assertFalse(release_complete({**release, "assets": []}, "sha", "hash"))
        self.assertFalse(release_complete(
            {**release, "assets": [{"name": current, "state": "open"}]}, "sha", "hash"))
        self.assertFalse(release_complete(
            {**release, "assets": [{"name": "buttercube-addon.apk", "state": "uploaded"}]},
            "sha", "hash"))
        self.assertFalse(release_complete(
            {**release, "body": release["body"] + f"build: {build}\n"}, "sha", "hash"))
        self.assertFalse(release_complete({**release, "body": None}, "sha", "hash"))

    def test_cleanup_keeps_current_previous_and_unrelated_assets(self):
        previous = 1_009_000
        current_code = VERSION_BASE + previous + 1
        previous_name = f"buttercube-addon-{VERSION_BASE + previous}.apk"
        older_name = f"buttercube-addon-{VERSION_BASE + previous - 1}.apk"
        release = {
            "body": f"build: {previous}\n",
            "assets": [{"name": name} for name in (
                previous_name, older_name, "buttercube-addon.apk", "other.apk")],
        }
        self.assertEqual([older_name], obsolete_assets(release, current_code))
        self.assertEqual([], obsolete_assets({**release, "body": ""}, current_code))
        self.assertEqual([], obsolete_assets({**release, "body": None}, current_code))


if __name__ == "__main__":
    unittest.main()
