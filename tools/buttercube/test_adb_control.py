import contextlib
import io
import json
import subprocess
import unittest
from unittest import mock

import adb_control


class AdbControlTest(unittest.TestCase):
    def test_extracts_json_from_indented_service_dump(self):
        output = (
            "SERVICE example\n  Client:\n"
            "    BUTTERCUBE_ADB_JSON_BEGIN\n"
            '    {"ok":true,"result":{"text":"hello"}}\n'
            "    BUTTERCUBE_ADB_JSON_END\n"
        )
        self.assertEqual(adb_control.extract_response(output)["result"]["text"], "hello")

    def test_rejects_truncated_or_ambiguous_frames(self):
        for output in (
            'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":true}\n',
            'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":true}\nBUTTERCUBE_ADB_JSON_END\n'
            'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":true}\nBUTTERCUBE_ADB_JSON_END\n',
        ):
            with self.subTest(output=output), self.assertRaises(ValueError):
                adb_control.extract_response(output)

    @mock.patch("adb_control.subprocess.run")
    def test_quotes_command_values_and_emits_json(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, 'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":true}\nBUTTERCUBE_ADB_JSON_END\n', ""
        )
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = adb_control.main(["--device", "serial", "run", "app:name with spaces"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(stdout.getvalue()), {"ok": True})
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["adb", "-s", "serial", "shell"])
        self.assertIn("'app:name with spaces'", command[4])

    @mock.patch("adb_control.subprocess.run")
    def test_error_response_has_nonzero_status(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, 'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":false}\nBUTTERCUBE_ADB_JSON_END\n', ""
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(adb_control.main(["info"]), 1)

    @mock.patch("adb_control.subprocess.run")
    def test_missing_service_explains_the_adb_output(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "Can't find service\n", "")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(adb_control.main(["info"]), 1)
        self.assertIn("Can't find service", stderr.getvalue())

    @mock.patch("adb_control.subprocess.run")
    def test_non_ascii_json_is_safe_on_legacy_console(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 0, 'BUTTERCUBE_ADB_JSON_BEGIN\n{"ok":true,"text":"\u65e5\u672c"}\n'
            'BUTTERCUBE_ADB_JSON_END\n', ""
        )
        output = io.BytesIO()
        stdout = io.TextIOWrapper(output, encoding="cp1252")
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(adb_control.main(["info"]), 0)
        stdout.flush()
        self.assertEqual(json.loads(output.getvalue())["text"], "\u65e5\u672c")

    @mock.patch("adb_control.subprocess.run")
    def test_non_ascii_adb_error_is_safe_on_legacy_console(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "", "\u65e5\u672c")
        output = io.BytesIO()
        stderr = io.TextIOWrapper(output, encoding="cp1252")
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(adb_control.main(["info"]), 1)
        stderr.flush()
        self.assertIn(b"\\u65e5\\u672c", output.getvalue())


if __name__ == "__main__":
    unittest.main()
