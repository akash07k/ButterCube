"""Opt-in end-to-end ADB diagnostics test against a prepared device."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest


@unittest.skipUnless(os.environ.get("BUTTERCUBE_DEVICE_TESTS") == "1", "device tests are opt-in")
class AdbControlDeviceTest(unittest.TestCase):
    def command(self, operation, *arguments):
        serial = os.environ.get("BUTTERCUBE_ADB_DEVICE")
        if not serial:
            self.fail("Set BUTTERCUBE_ADB_DEVICE to the intended device serial")
        helper = Path(__file__).with_name("adb_control.py")
        command = [sys.executable, str(helper), "--device", serial]
        if os.environ.get("BUTTERCUBE_ADB"):
            command += ["--adb", os.environ["BUTTERCUBE_ADB"]]
        if os.environ.get("BUTTERCUBE_ADB_COMPONENT"):
            command += ["--component", os.environ["BUTTERCUBE_ADB_COMPONENT"]]
        completed = subprocess.run(
            command + [operation, *arguments], capture_output=True, text=True, timeout=120
        )
        self.assertEqual(completed.returncode, 0, completed.stderr + completed.stdout)
        result = json.loads(completed.stdout)
        self.assertTrue(result["ok"], result)
        return result["result"]

    def test_command_focus_speech_wait_snapshot_and_diff(self):
        info = self.command("info")
        self.assertTrue(info["active"])
        commands = []
        offset = 0
        while True:
            page = self.command("commands", f"--offset={offset}")
            commands.extend(item["id"] for item in page["commands"])
            if not page["hasMore"]:
                break
            offset = page["nextOffset"]
        self.assertIn("NEXT", commands)
        self.assertIn("REPEAT_LAST_SPOKEN_PHRASE", commands)

        focus = self.command("focus")["accessibilityFocus"]
        self.assertIsNotNone(focus, "Open a screen with accessible items before running this test")
        if focus.get("id"):
            condition = f"--focus-id={focus['id']}"
        else:
            text = focus.get("text") or focus.get("description")
            self.assertTrue(text, "The focused item has neither an ID nor text")
            condition = f"--focus-text={text}"
        self.assertEqual(self.command("wait", condition, "--timeout-ms=0")["status"], "matched")
        before = self.command("info")["speechSequence"]
        self.assertEqual(self.command("run", "NEXT", "--wait-ms=1500")["status"], "dispatched")
        self.assertIsNotNone(self.command("focus")["accessibilityFocus"])
        entries = self.command("speech", f"--since={before}")["entries"]
        self.assertTrue(entries, "NEXT did not produce observable speech")

        # A cursor set before dispatch lets the wait find speech submitted immediately.
        expected = entries[-1]["text"]
        self.assertEqual(
            self.command("wait", f"--speech={expected}", f"--since={before}", "--timeout-ms=1000")["status"],
            "matched",
        )
        self.assertEqual(self.command("run", "REPEAT_LAST_SPOKEN_PHRASE")["status"], "dispatched")

        started = time.monotonic()
        timeout = self.command(
            "wait", "--speech=buttercube-test-unmatched-phrase-63914", "--timeout-ms=6000"
        )
        self.assertEqual(timeout["status"], "timeout")
        self.assertGreaterEqual(time.monotonic() - started, 5.5)

        with tempfile.TemporaryDirectory() as directory:
            before_path = str(Path(directory) / "before.json")
            after_path = str(Path(directory) / "after.json")
            first = self.command("snapshot", f"--output={before_path}")
            second = self.command("snapshot", f"--output={after_path}")
            self.assertGreater(first["nodes"], 0)
            self.assertGreater(second["nodes"], 0)
            comparison = self.command("diff", before_path, after_path)
            self.assertFalse(comparison["windowChanged"])


if __name__ == "__main__":
    unittest.main()
