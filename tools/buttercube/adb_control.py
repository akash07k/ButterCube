#!/usr/bin/env python3
"""Invoke ButterCube's ADB control interface and print its JSON response."""

import argparse
import json
import shlex
import subprocess
import sys
import time

import screen_tree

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


def request(args, operation, arguments):
    remote = [
        "dumpsys", "-t", "15" if operation == "wait" else "10", "activity", "service",
        args.component, "adb_control", operation, *arguments,
    ]
    command = [args.adb]
    if args.device:
        command.extend(("-s", args.device))
    command.extend(("shell", " ".join(shlex.quote(value) for value in remote)))
    result = subprocess.run(
        command, capture_output=True, text=True, encoding="utf-8", check=False, timeout=20
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"ADB exited with status {result.returncode}")
    try:
        return extract_response(result.stdout)
    except ValueError as error:
        details = result.stdout.strip()
        raise RuntimeError(f"{error}: {details}" if details else str(error)) from error


def wait(args, arguments):
    started = request(args, "wait-start", arguments)
    if not started["ok"]:
        return started
    result = started.get("result")
    if not isinstance(result, dict) or result.get("status") != "pending" or not isinstance(result.get("id"), str):
        raise ValueError("Invalid wait-start response")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        response = request(args, "wait-result", [f"--id={result['id']}"])
        if not response["ok"]:
            return response
        state = response.get("result")
        if not isinstance(state, dict):
            raise ValueError("Invalid wait-result response")
        if state.get("status") == "complete":
            completed = state.get("response")
            if not isinstance(completed, dict) or not isinstance(completed.get("ok"), bool):
                raise ValueError("Invalid completed wait response")
            return completed
        if state.get("status") != "pending":
            raise ValueError("Invalid wait-result status")
        time.sleep(0.2)
    raise RuntimeError("Wait result was not received before the client deadline")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", help="ADB device serial")
    parser.add_argument("--adb", default="adb", help="ADB executable")
    parser.add_argument("--component", default=DEFAULT_COMPONENT, help="Service component")
    parser.add_argument("operation", choices=(
        "info", "commands", "run", "focus", "tree", "speech", "wait", "snapshot", "diff"
    ))
    parser.add_argument("arguments", nargs=argparse.REMAINDER, help="Operation arguments")
    args = parser.parse_args(argv)

    try:
        if args.operation == "snapshot":
            options = argparse.ArgumentParser(prog="adb_control.py snapshot")
            options.add_argument("--window", default="active")
            options.add_argument("--max-nodes", type=int, default=10000)
            options.add_argument("--output", required=True, help="Output JSON file")
            opts = options.parse_args(args.arguments)
            if opts.window != "active" and not opts.window.isdecimal():
                raise ValueError("window must be active or a numeric window ID")

            def fetch(window, path, offset, limit):
                response = request(args, "tree", [
                    f"--window={window}", f"--path={path}",
                    f"--offset={offset}", f"--limit={limit}",
                ])
                if not response["ok"]:
                    raise RuntimeError(json.dumps(response["error"]))
                return response["result"]

            snapshot = screen_tree.capture(fetch, opts.window, opts.max_nodes)
            with open(opts.output, "w", encoding="utf-8", newline="\n") as out:
                json.dump(snapshot, out, ensure_ascii=True, indent=2)
                out.write("\n")
            response = {"ok": True, "operation": "snapshot", "result": {
                "file": opts.output, "nodes": len(snapshot["nodes"]),
                "unavailablePaths": snapshot["unavailablePaths"],
                "atomic": False,
            }}
        elif args.operation == "diff":
            options = argparse.ArgumentParser(prog="adb_control.py diff")
            options.add_argument("before")
            options.add_argument("after")
            opts = options.parse_args(args.arguments)
            with open(opts.before, encoding="utf-8") as file:
                before = json.load(file)
            with open(opts.after, encoding="utf-8") as file:
                after = json.load(file)
            response = {"ok": True, "operation": "diff", "result": screen_tree.compare(before, after)}
        elif args.operation == "wait":
            response = wait(args, args.arguments)
        else:
            response = request(args, args.operation, args.arguments)
    except (OSError, UnicodeError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        message = f"ADB control failed: {error}".encode("ascii", "backslashreplace").decode("ascii")
        print(message, file=sys.stderr)
        return 1
    print(json.dumps(response))
    return 0 if response["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
