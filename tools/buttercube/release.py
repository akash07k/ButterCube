#!/usr/bin/env python3
"""Check release state and allocate a Play-compatible build number."""

import json
import re
import sys
from pathlib import Path


VERSION_BASE = 100_000_000
MAX_VERSION_CODE = 2_100_000_000
COUNTER_NAME = "ButterCube version counter"
COUNTER_TAG = "buttercube-version-counter"
SHA = r"(?:[0-9a-f]{40}|[0-9a-f]{64})"


def buttercube_patch(body: str) -> int | None:
    lines = [line for line in body.splitlines() if line.startswith("buttercube:")]
    if not lines:
        return None
    match = re.fullmatch(r"buttercube: 1\.0\.(0|[1-9][0-9]*)", lines[0])
    if len(lines) != 1 or not match:
        raise ValueError("Invalid ButterCube version.")
    return int(match.group(1))


def version_name(version_gradle: str, buttercube: str) -> str:
    versions = re.findall(r'^[ \t]*sandflyVersion = "([0-9]+(?:\.[0-9]+)+)"[ \t]*$',
                          version_gradle, re.MULTILINE)
    if len(versions) != 1:
        raise ValueError("Cannot determine the upstream version in version.gradle.")
    return f"{versions[0]}.{buttercube}"


def release_build(release: dict) -> int | None:
    builds = [re.fullmatch(r"build: ([0-9]+)", line)
              for line in (release.get("body") or "").splitlines()]
    builds = [int(match.group(1)) for match in builds if match]
    if len(builds) != 1 or not 0 < builds[0] <= MAX_VERSION_CODE - VERSION_BASE:
        return None
    return builds[0]


def counter_state(releases: list) -> tuple[dict | None, int, int]:
    counters = [release for page in releases for release in page
                if release["tag_name"] == COUNTER_TAG
                or (release.get("name") == COUNTER_NAME
                    and re.fullmatch(r"untagged-[0-9a-f]+", release["tag_name"]))]
    selected = None
    highest_version = VERSION_BASE
    highest_patch = -1
    for counter in counters:
        body = counter.get("body") or ""
        match = re.fullmatch(
            rf"version: ([0-9]+)(?:\nbuttercube: 1\.0\.(?:0|[1-9][0-9]*))?"
            rf"(?:\ncompleted-upstream: {SHA}\ncompleted-main: {SHA})?\n?", body)
        if (counter.get("draft") is not True or not match or
                type(counter.get("id")) is not int or counter["id"] < 1):
            raise ValueError("The version counter is invalid; do not overwrite it.")
        version = int(match.group(1))
        if not VERSION_BASE < version <= MAX_VERSION_CODE:
            raise ValueError("The version counter is outside the supported range.")
        patch = buttercube_patch(body)
        if patch is not None:
            highest_patch = max(highest_patch, patch)
        if selected is None or version > highest_version:
            selected = counter
            highest_version = version
    return selected, highest_version, highest_patch


def next_version(releases: list, addon: dict | None, bundles: dict | None,
                 apks: dict | None) -> tuple[int, int | None, str]:
    counter, counter_version, counter_patch = counter_state(releases)
    versions = [VERSION_BASE]
    patches = [-1]
    counter_id = None
    if counter is not None:
        counter_id = counter["id"]
        versions.append(counter_version)
        patches.append(counter_patch)
    if addon is not None:
        build = release_build(addon)
        if build is None:
            raise ValueError("The previous add-on release has no valid build number.")
        versions.append(VERSION_BASE + build)
        patch = buttercube_patch(addon.get("body") or "")
        if patch is not None:
            patches.append(patch)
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
    return code, counter_id, f"1.0.{max(patches) + 1}"


def release_complete(releases: list, upstream: str, main: str) -> bool:
    counter, _, _ = counter_state(releases)
    if counter is None:
        return False
    lines = counter["body"].splitlines()
    return f"completed-upstream: {upstream}" in lines and f"completed-main: {main}" in lines


def counter_body(code: int, buttercube: str, previous: dict | None) -> str:
    body = f"version: {code}\nbuttercube: {buttercube}"
    if previous is not None:
        lines = previous["body"].splitlines()
        body += "".join(f"\n{line}" for line in lines if line.startswith("completed-"))
    return body


if __name__ == "__main__":
    if sys.argv[1] == "version":
        releases = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        addon = json.loads(Path(sys.argv[3]).read_text(encoding="utf-8")) if sys.argv[4] == "true" else None
        bundles = json.loads(Path(sys.argv[5]).read_text(encoding="utf-8")) if sys.argv[5] != "-" else None
        apks = json.loads(Path(sys.argv[6]).read_text(encoding="utf-8")) if sys.argv[6] != "-" else None
        code, counter_id, buttercube = next_version(releases, addon, bundles, apks)
        previous, _, _ = counter_state(releases)
        name = version_name(Path(sys.argv[7]).read_text(encoding="utf-8"), buttercube)
        Path(sys.argv[8]).write_text(counter_body(code, buttercube, previous), encoding="utf-8")
        print(f"build={code - VERSION_BASE}\ncode={code}\ncounter_id={counter_id or ''}"
              f"\nbuttercube={buttercube}\nname={name}")
    elif sys.argv[1] == "complete":
        releases = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        print(f"complete={str(release_complete(releases, sys.argv[3], sys.argv[4])).lower()}")
    elif sys.argv[1] == "mark":
        counter = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        validated, version, _ = counter_state([[counter]])
        upstream, main = sys.argv[4:6]
        if (validated is None or version != int(sys.argv[3])
                or not re.fullmatch(SHA, upstream) or not re.fullmatch(SHA, main)):
            raise ValueError("The reservation or source commits changed; do not mark the release.")
        lines = [line for line in counter["body"].splitlines()
                 if not line.startswith("completed-")]
        print("\n".join(lines + [f"completed-upstream: {upstream}", f"completed-main: {main}"]))
    else:
        raise ValueError(f"Unknown command: {sys.argv[1]}")
