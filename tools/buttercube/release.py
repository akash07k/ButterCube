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


def next_version(releases: list, addon: dict | None, bundles: dict | None,
                 apks: dict | None) -> tuple[int, int | None]:
    counters = [release for page in releases for release in page
                if release["tag_name"] == "buttercube-version-counter"]
    if len(counters) > 1:
        raise ValueError("Multiple version counters exist.")
    versions = [VERSION_BASE]
    counter_id = None
    if counters:
        counter = counters[0]
        match = re.fullmatch(r"version: ([0-9]+)\n?", counter.get("body") or "")
        if (counter.get("draft") is not True or not match or
                type(counter.get("id")) is not int or counter["id"] < 1):
            raise ValueError("The version counter is invalid; do not overwrite it.")
        counter_id = counter["id"]
        counter_version = int(match.group(1))
        if not VERSION_BASE < counter_version <= MAX_VERSION_CODE:
            raise ValueError("The version counter is outside the supported range.")
        versions.append(counter_version)
    if addon is not None:
        build = release_build(addon)
        if build is None:
            raise ValueError("The previous add-on release has no valid build number.")
        versions.append(VERSION_BASE + build)
        for asset in addon["assets"]:
            match = re.fullmatch(r"buttercube-addon-([0-9]+)\.apk", asset["name"])
            if match:
                versions.append(int(match.group(1)))
    for data, key in ((bundles, "bundles"), (apks, "apks")):
        if data is not None:
            for item in data.get(key, []):
                version = item["versionCode"]
                if type(version) is not int or version < 1:
                    raise ValueError(f"Invalid Play {key} version code.")
                versions.append(version)
    if any(version < 1 or version > MAX_VERSION_CODE for version in versions):
        raise ValueError("A recorded version code is outside the supported range.")
    code = max(versions) + 1
    if code > MAX_VERSION_CODE:
        raise ValueError("The workflow has exhausted its Play version codes.")
    return code, counter_id


def release_complete(release: dict, upstream: str, main: str) -> bool:
    if release.get("draft"):
        return False
    lines = (release.get("body") or "").splitlines()
    if f"upstream: {upstream}" not in lines or f"main: {main}" not in lines:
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
        releases = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        addon = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if sys.argv[4] == "true" else None
        bundles = json.loads(Path(sys.argv[5]).read_text(encoding="utf-8")) if sys.argv[5] != "-" else None
        apks = json.loads(Path(sys.argv[6]).read_text(encoding="utf-8")) if sys.argv[6] != "-" else None
        code, counter_id = next_version(releases, addon, bundles, apks)
        print(f"build={code - VERSION_BASE}\ncode={code}\ncounter_id={counter_id or ''}")
    elif sys.argv[1] == "complete":
        release = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print(f"complete={str(release_complete(release, sys.argv[3], sys.argv[4])).lower()}")
    elif sys.argv[1] == "obsolete":
        release = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print("\n".join(obsolete_assets(release, int(sys.argv[3]))))
    else:
        raise ValueError(f"Unknown command: {sys.argv[1]}")
