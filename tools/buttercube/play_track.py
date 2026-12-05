#!/usr/bin/env python3
"""Decide whether an upload to the target Play track is needed."""

import json
import sys
from pathlib import Path


def upload_needed(track: dict, version_code: int) -> bool:
    versions = [
        (int(version), release.get("status"))
        for release in track.get("releases", [])
        for version in release.get("versionCodes", [])
    ]
    if any(version > version_code for version, _ in versions):
        raise ValueError("Play already has a newer version on the target track.")
    matches = [status for version, status in versions if version == version_code]
    if matches:
        raise ValueError("This reserved version already exists on Play; do not upload it again.")
    return True


if __name__ == "__main__":
    track = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(f"upload={str(upload_needed(track, int(sys.argv[2]))).lower()}")
