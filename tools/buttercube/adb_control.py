#!/usr/bin/env python3
"""Invoke ButterCube's ADB control interface and print its JSON response."""

import argparse
import json
import shlex
import subprocess
import sys

BEGIN = "BUTTERCUBE_ADB_JSON_BEGIN"
END = "BUTTERCUBE_ADB_JSON_END"
DEFAULT_COMPONENT = (
    "io.github.akash07k.buttercube/"
    "com.google.android.marvin.talkback.TalkBackService"
)


def extract_response(output):
    lines = output.splitlines()
    starts = [index for index, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [index for index, line in enumerate(lines) if line.strip() == END]
    if len(starts) != 1 or len(ends) != 1 or ends[0] != starts[0] + 2:
        raise ValueError("Missing or incomplete ButterCube JSON response")
    response = json.loads(lines[starts[0] + 1].strip())
    if not isinstance(response, dict) or not isinstance(response.get("ok"), bool):
        raise ValueError("Invalid ButterCube JSON response")
    return response


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", help="ADB device serial")
    parser.add_argument("--adb", default="adb", help="ADB executable")
    parser.add_argument("--component", default=DEFAULT_COMPONENT, help="Service component")
    parser.add_argument("operation", choices=("info", "commands", "run", "focus", "tree", "speech"))
    parser.add_argument("arguments", nargs=argparse.REMAINDER, help="Operation arguments")
    args = parser.parse_args(argv)

    remote = [
        "dumpsys", "-t", "10", "activity", "service",
        args.component, "adb_control", args.operation, *args.arguments,
    ]
    command = [args.adb]
    if args.device:
        command.extend(("-s", args.device))
    command.extend(("shell", " ".join(shlex.quote(value) for value in remote)))
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", check=False, timeout=20
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or f"ADB exited with status {result.returncode}")
        try:
            response = extract_response(result.stdout)
        except ValueError as error:
            details = result.stdout.strip()
            raise RuntimeError(f"{error}: {details}" if details else str(error)) from error
    except (OSError, UnicodeError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        message = f"ADB control failed: {error}".encode("ascii", "backslashreplace").decode("ascii")
        print(message, file=sys.stderr)
        return 1
    print(json.dumps(response))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
