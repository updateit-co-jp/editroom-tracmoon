#!/usr/bin/env python3
# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

"""Map EDITROOM Git tags to Python package versions (PEP 440)."""
import re
import sys

NUMBER = r"(?:0|[1-9][0-9]*)"
TAG = re.compile(rf"v({NUMBER}\.{NUMBER}\.{NUMBER})(?:\.release|-dev-([1-9][0-9]{{7}}))")


def wheel_version(tag):
    match = TAG.fullmatch(tag)
    if not match:
        raise ValueError("expected vX.Y.Z.release or vX.Y.Z-dev-YYYYMMDD")
    return match[1] + (".dev" + match[2] if match[2] else "")


def self_test():
    assert wheel_version("v1.8.0.release") == "1.8.0"
    assert wheel_version("v1.8.0-dev-20261218") == "1.8.0.dev20261218"
    for bad in ("v1.8.0", "v1.8.0.relrease", "v1.8.0-release",
                "v.1.8.0.release", "v1.8.0.RELEASE", "v01.8.0.release",
                "v1.8.0-dev-2026121", "v1.8.0-dev-20261218.release"):
        try:
            wheel_version(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted invalid release tag: {bad}")


if __name__ == "__main__":
    if sys.argv[1:] == ["--test"]:
        self_test()
    elif len(sys.argv) == 2:
        try:
            print(wheel_version(sys.argv[1]))
        except ValueError as exc:
            sys.exit(f"Invalid release tag: {exc}")
    else:
        sys.exit("usage: release-wheel-version.py --test | <tag>")
