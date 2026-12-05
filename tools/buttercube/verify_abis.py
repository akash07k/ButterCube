#!/usr/bin/env python3
"""Verify that ButterCube artifacts contain only ARM64 native libraries."""

import argparse
from pathlib import Path
from zipfile import ZipFile


def verify_arm64(path: Path, bundle: bool = False) -> None:
    with ZipFile(path) as archive:
        abis = set()
        for name in archive.namelist():
            parts = name.split("/")
            if not name.endswith(".so"):
                continue
            if bundle and len(parts) >= 4 and parts[1] == "lib":
                abis.add(parts[2])
            elif not bundle and len(parts) >= 3 and parts[0] == "lib":
                abis.add(parts[1])
    if abis != {"arm64-v8a"}:
        raise ValueError(f"{path}: expected only arm64-v8a native libraries, found {sorted(abis)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("app", type=Path)
    parser.add_argument("addon", type=Path)
    args = parser.parse_args()
    verify_arm64(args.bundle, bundle=True)
    verify_arm64(args.app)
    verify_arm64(args.addon)


if __name__ == "__main__":
    main()
