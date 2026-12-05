import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from release import MAX_VERSION_CODE, VERSION_BASE, build_number, obsolete_assets, release_complete


class ReleaseTest(unittest.TestCase):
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

    def test_build_numbers_increase_for_runs_and_attempts(self):
        self.assertLess(build_number(1, 1), build_number(1, 2))
        self.assertLess(build_number(1, 1000), build_number(2, 1))
        for run, attempt in ((0, 1), (1, 0), (1, 1001), (2_000_000, 1)):
            with self.subTest(run=run, attempt=attempt):
                with self.assertRaises(ValueError):
                    build_number(run, attempt)
        self.assertLessEqual(VERSION_BASE + build_number(1, 1), MAX_VERSION_CODE)
        self.assertEqual(MAX_VERSION_CODE, VERSION_BASE + build_number(1_999_000, 1))
        with self.assertRaises(ValueError):
            build_number(1_999_000, 2)

    def test_release_requires_matching_sources_and_uploaded_versioned_asset(self):
        build = build_number(1, 1)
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
        previous = build_number(2, 1)
        current_code = VERSION_BASE + build_number(3, 1)
        previous_name = f"buttercube-addon-{VERSION_BASE + previous}.apk"
        older_name = f"buttercube-addon-{VERSION_BASE + build_number(1, 1)}.apk"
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
