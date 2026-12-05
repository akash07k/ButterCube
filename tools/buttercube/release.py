#!/usr/bin/env python3
"""Check release state and allocate a Play-compatible build number."""

import json
import re
import sys
from pathlib import Path


VERSION_BASE = 100_000_000
MAX_VERSION_CODE = 2_100_000_000


def release_build(release: dict) -> int | None:
    builds = [re.fullmatch(r"build: ([0-9]+)", line)
              for line in (release.get("body") or "").splitlines()]
    builds = [int(match.group(1)) for match in builds if match]
    if len(builds) != 1 or not 0 < builds[0] <= MAX_VERSION_CODE - VERSION_BASE:
        return None
    return builds[0]


def build_number(run: int, attempt: int) -> int:
    if run < 1 or not 1 <= attempt <= 1000:
        raise ValueError("Invalid workflow run number or attempt.")
    build = 1_000_000 + run * 1000 + attempt - 1
    if VERSION_BASE + build > MAX_VERSION_CODE:
        raise ValueError("The workflow has exhausted its Play version codes.")
    return build


def release_complete(release: dict, upstream: str, config: str) -> bool:
    if release.get("draft"):
        return False
    lines = (release.get("body") or "").splitlines()
    if f"upstream: {upstream}" not in lines or f"config: {config}" not in lines:
        return False
    build = release_build(release)
    if build is None:
        return False
    name = f"buttercube-addon-{VERSION_BASE + build}.apk"
    return any(asset["name"] == name and asset["state"] == "uploaded"
               for asset in release["assets"])


def obsolete_assets(release: dict, version_code: int) -> list[str]:
    previous = release_build(release)
    if previous is None:
        return []
    keep = {
        f"buttercube-addon-{VERSION_BASE + previous}.apk",
        f"buttercube-addon-{version_code}.apk",
    }
    return [asset["name"] for asset in release["assets"]
            if re.fullmatch(r"buttercube-addon-[0-9]+\.apk", asset["name"])
            and asset["name"] not in keep]


if __name__ == "__main__":
    if sys.argv[1] == "version":
        build = build_number(int(sys.argv[2]), int(sys.argv[3]))
        print(f"build={build}\ncode={VERSION_BASE + build}")
    elif sys.argv[1] == "complete":
        release = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print(f"complete={str(release_complete(release, sys.argv[3], sys.argv[4])).lower()}")
    elif sys.argv[1] == "obsolete":
        release = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print("\n".join(obsolete_assets(release, int(sys.argv[3]))))
    else:
        raise ValueError(f"Unknown command: {sys.argv[1]}")
