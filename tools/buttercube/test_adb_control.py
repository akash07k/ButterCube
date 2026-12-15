import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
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

    @mock.patch("adb_control.time.sleep")
    @mock.patch("adb_control.request")
    def test_wait_retrieves_the_completed_raw_protocol_response(self, request, sleep):
        complete = {"version": 1, "ok": True, "operation": "wait",
                    "result": {"status": "matched", "entry": {"text": "ready"}}}
        request.side_effect = [
            {"ok": True, "result": {"status": "pending", "id": "token"}},
            {"ok": True, "result": {"status": "pending"}},
            {"ok": True, "result": {"status": "complete", "response": complete}},
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(adb_control.main(["wait", "--speech=ready"]), 0)
        self.assertEqual(json.loads(output.getvalue()), complete)
        self.assertEqual([call.args[1:] for call in request.call_args_list], [
            ("wait-start", ["--speech=ready"]),
            ("wait-result", ["--id=token"]),
            ("wait-result", ["--id=token"]),
        ])
        sleep.assert_called_once()

    @mock.patch("adb_control.request")
    def test_wait_surfaces_a_completed_service_error(self, request):
        failure = {"version": 1, "ok": False, "operation": "wait",
                   "error": {"code": "speech_missed", "message": "missed"}}
        request.side_effect = [
            {"ok": True, "result": {"status": "pending", "id": "token"}},
            {"ok": True, "result": {"status": "complete", "response": failure}},
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(adb_control.main(["wait", "--speech=ready"]), 1)
        self.assertEqual(json.loads(output.getvalue()), failure)

    @mock.patch("adb_control.request")
    def test_snapshot_and_offline_diff(self, request):
        request.return_value = {"ok": True, "result": {
            "windows": [{"id": 5}], "windowId": 5, "path": "", "offset": 0,
            "node": {"text": "first"}, "totalChildren": 0, "children": [],
            "hasMore": False, "nextOffset": None,
        }}
        with tempfile.TemporaryDirectory() as directory:
            first = str(Path(directory) / "first.json")
            second = str(Path(directory) / "second.json")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(adb_control.main(["snapshot", "--output", first]), 0)
                request.return_value["result"]["node"]["text"] = "second"
                self.assertEqual(adb_control.main(["snapshot", "--output", second]), 0)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(adb_control.main(["diff", first, second]), 0)
            result = json.loads(output.getvalue())["result"]
            self.assertEqual(result["changed"][""]["text"]["after"], "second")
            self.assertEqual(request.call_count, 2)


if __name__ == "__main__":
    unittest.main()
