#!/usr/bin/env python3
"""Build the file manifest of an official PrestaShop release zip.

The manifest lists every file of the shop as shipped in the release (paths relative
to the shop root, before installation): {"path": [sha1, size]}.

Supported layouts:
  - 1.6.x: outer zip with a top-level "prestashop/" folder;
  - 1.7+ / 8 / 9: outer zip containing a nested "prestashop.zip".

Usage: build_manifest.py ZIP OUT.json.gz [--ref REF] [--edition EDITION] [--source-url URL]
Stdlib only.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import zipfile

CHUNK = 1024 * 1024


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def open_shop_archive(zip_path, tmpdir):
    """Return (ZipFile, prefix) giving access to the shop files."""
    outer = zipfile.ZipFile(zip_path)
    names = outer.namelist()
    if "prestashop.zip" in names:
        inner_path = os.path.join(tmpdir, "prestashop.zip")
        with outer.open("prestashop.zip") as src, open(inner_path, "wb") as dst:
            shutil.copyfileobj(src, dst, CHUNK)
        outer.close()
        return zipfile.ZipFile(inner_path), ""
    if any(norm(n).startswith("prestashop/") for n in names):
        return outer, "prestashop/"
    raise SystemExit("unknown release layout: %s" % zip_path)


def norm(name):
    """Normalize a zip entry name (some releases contain "prestashop//x")."""
    return re.sub(r"/+", "/", name.replace("\\", "/"))


def detect_version(zf, prefix):
    """Read the PrestaShop version shipped in the release (sanity check)."""
    candidates = [
        ("install/install_version.php", r"_PS_INSTALL_VERSION_['\"]\s*,\s*['\"]([^'\"]+)"),
        ("src/Core/Version.php", r"const VERSION\s*=\s*['\"]([^'\"]+)"),
        ("app/AppKernel.php", r"const VERSION\s*=\s*['\"]([^'\"]+)"),
    ]
    names = {norm(n): n for n in zf.namelist()}
    for path, rx in candidates:
        if prefix + path in names:
            m = re.search(rx, zf.read(names[prefix + path]).decode("utf-8", "replace"))
            if m:
                return m.group(1)
    return None


def build(zip_path, ref=None, edition=None, source_url=None):
    tmpdir = tempfile.mkdtemp(prefix="psmanifest-")
    try:
        zf, prefix = open_shop_archive(zip_path, tmpdir)
        files = {}
        for info in zf.infolist():
            name = norm(info.filename)
            if name.endswith("/") or not name.startswith(prefix):
                continue
            rel = name[len(prefix):].lstrip("/")
            if not rel:
                continue
            h = hashlib.sha1()
            with zf.open(info) as f:
                for block in iter(lambda: f.read(CHUNK), b""):
                    h.update(block)
            files[rel] = [h.hexdigest(), info.file_size]
        version = detect_version(zf, prefix)
        zf.close()
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return {
        "format": 1,
        "ref": ref,
        "ps_version": version,
        "edition": edition,
        "source_url": source_url,
        "zip_sha256": sha256_file(zip_path),
        "zip_size": os.path.getsize(zip_path),
        "file_count": len(files),
        "total_size": sum(v[1] for v in files.values()),
        "files": dict(sorted(files.items())),
    }


def write_manifest(manifest, out_path):
    data = json.dumps(manifest, separators=(",", ":"), sort_keys=False).encode("utf-8")
    with gzip.GzipFile(out_path, "wb", mtime=0) as f:
        f.write(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip")
    ap.add_argument("out")
    ap.add_argument("--ref")
    ap.add_argument("--edition")
    ap.add_argument("--source-url")
    a = ap.parse_args()
    m = build(a.zip, a.ref, a.edition, a.source_url)
    write_manifest(m, a.out)
    print("%s: %s files, version %s" % (a.out, m["file_count"], m["ps_version"]), file=sys.stderr)


if __name__ == "__main__":
    main()
