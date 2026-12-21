#!/usr/bin/env bash

# Copyright (c) 2026 update it, Inc. All rights reserved.
#
# This program and the accompanying materials are made available under the
# terms of the Modified BSD License which accompanies this distribution in
# COPYING and is available at https://trac.edgewall.org/wiki/TracLicense.

#
# Build the offline install bundle: a zip holding the Trac wheel and every
# runtime dependency wheel (all extras), pinned by uv.lock, for Linux x86_64
# and aarch64 on CPython 3.14.  The bundle is installed with
# `uv pip install --no-index --find-links ./wheels`, so no package index is
# needed on the target machine.
#
# Usage: contrib/make-offline-bundle.sh <version>   (run from the repository root)
#   <version>  the wheel version, e.g. 1.8.0 or 1.8.0.dev20261214
#   The Trac wheel dist/trac-<version>-py3-none-any.whl must already exist.
#
# Output: temp/bundle/trac-bundle-<version>-linux-cp314.zip
set -euo pipefail

version=${1:?usage: contrib/make-offline-bundle.sh <version>}
repo=$(pwd -P)
if [[ -L "$repo/temp" ]]; then
    echo "./temp must be a directory inside the checkout" >&2
    exit 1
fi
mkdir -p "$repo/temp"
export TMPDIR="$repo/temp"

trac_wheel="$repo/dist/trac-$version-py3-none-any.whl"
if [[ ! -f "$trac_wheel" ]]; then
    echo "Trac wheel not found: $trac_wheel" >&2
    exit 1
fi

name="trac-bundle-$version"
out="$repo/temp/bundle"
stage="$out/$name"
requirements="$out/requirements.txt"
rm -rf "$out"
mkdir -p "$stage/wheels" "$stage/THIRD-PARTY-LICENSES"

# Every extra that ships wheels.  "postgresql" and "psycopg2" are left out on
# purpose: they pull the sdist-only psycopg2, which needs libpq at build time.
# "psycopg2-binary" provides the PostgreSQL driver instead.
extras=(babel pygments markdown rest textile mysql psycopg2-binary)
extra_flags=()
for extra in "${extras[@]}"; do
    extra_flags+=(--extra "$extra")
done

# Versions and hashes come from uv.lock as is (--frozen: never re-resolve).
uv export --frozen --no-default-groups --group offline-auth --no-emit-project "${extra_flags[@]}" \
    -o "$requirements" > /dev/null
if grep -qiE '^psycopg2==' "$requirements"; then
    echo "psycopg2 (sdist only) must not be part of the bundle" >&2
    exit 1
fi

# The export is fully pinned, so --no-deps loses nothing; it is required by pip
# when --platform is given.  --require-hashes verifies every downloaded file.
download() {
    local -a platforms=()
    local platform
    for platform in "$@"; do
        platforms+=(--platform "$platform")
    done
    uv run --no-project --python 3.14 --with pip python -m pip download \
        --requirement "$requirements" --require-hashes --no-deps \
        --only-binary=:all: --python-version 3.14 \
        --implementation cp --abi cp314 --abi abi3 --abi none \
        "${platforms[@]}" --dest "$stage/wheels" --quiet --no-cache-dir
}
download manylinux2014_x86_64 manylinux_2_17_x86_64 manylinux_2_28_x86_64 \
    manylinux_2_34_x86_64 linux_x86_64 any
download manylinux2014_aarch64 manylinux_2_17_aarch64 manylinux_2_28_aarch64 \
    manylinux_2_34_aarch64 linux_aarch64 any

cp "$trac_wheel" "$stage/wheels/"

# Collect the license files and the metadata of every bundled wheel.
uv run --no-project python -I - "$stage" <<'PY'
from email.parser import BytesParser
from pathlib import Path
import sys
import zipfile

stage = Path(sys.argv[1])
notices = []
for wheel in sorted((stage / "wheels").glob("*.whl")):
    with zipfile.ZipFile(wheel) as zf:
        names = zf.namelist()
        metadata = next(n for n in names if n.endswith(".dist-info/METADATA"))
        meta = BytesParser().parsebytes(zf.read(metadata), headersonly=True)
        project = meta["Name"]
        license_name = (meta["License-Expression"] or meta["License"] or
                        "; ".join(c for c in meta.get_all("Classifier", [])
                                  if c.startswith("License ::")) or
                        "see license files")
        license_name = " ".join(license_name.split())[:200]
        notices.append(f"{project} {meta['Version']}: {license_name}")
        dest = stage / "THIRD-PARTY-LICENSES" / f"{project}-{meta['Version']}"
        for n in names:
            parts = n.split("/")
            if (len(parts) > 1 and parts[0].endswith(".dist-info") and
                    parts[-1] and
                    (parts[1] in ("licenses", "LICENSE", "LICENSES") or
                     parts[-1].upper().startswith(("LICENSE", "LICENCE",
                                                   "COPYING", "NOTICE",
                                                   "AUTHORS")))):
                target = dest.joinpath(*parts[1:])
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(n))
(stage / "THIRD-PARTY-NOTICES.txt").write_text(
    "Third-party packages bundled in wheels/ and their declared licenses.\n"
    "License files are in THIRD-PARTY-LICENSES/.\n\n" +
    "\n".join(sorted(set(notices))) + "\n", encoding="utf-8")
PY

cp "$repo/contrib/offline-bundle-README.txt" "$stage/README.txt"
uv run --no-project python -I - "$stage" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys

stage = Path(sys.argv[1])
lines = [f"{sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(stage).as_posix()}"
         for p in sorted(stage.rglob("*"))
         if p.is_file() and p.name != "SHA256SUMS"]
(stage / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
PY

(cd "$out" && uv run --no-project python -I -m zipfile -c "$name-linux-cp314.zip" "$name")
echo "$out/$name-linux-cp314.zip"
