#!/usr/bin/env python3
"""Mirror official PrestaShop releases and publish their file manifests.

For every stable release >= MIN_VERSION found upstream and missing here:
  1. download the official zip;
  2. build its manifest (scripts/build_manifest.py);
  3. create a GitHub release in this repository with two assets:
     prestashop-<ref>.zip (untouched copy) and manifest-<ref>.json.gz;
  4. record it in index.json.

Upstream sources:
  - https://assets.prestashop3.com/dst/edition/corporate/edition_versions.js
    (official list: community zips up to 8.x, "Classic" edition zips for 9.x);
  - GitHub releases of PrestaShop/PrestaShop (zip assets).

Env: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Usage: sync.py [--limit N] [--only REF ...] [--dry-run]
Stdlib only.
"""
import argparse
import datetime
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_manifest  # noqa: E402

MIN_VERSION = (1, 6, 1, 6)
EDITION_LIST_URL = "https://assets.prestashop3.com/dst/edition/corporate/edition_versions.js"
UPSTREAM_REPO = "PrestaShop/PrestaShop"
API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX_PATH = os.path.join(ROOT, "index.json")
UNSTABLE = re.compile(r"(alpha|beta|rc)", re.I)
USER_AGENT = "prestashop-release-manifests-sync"


def log(msg):
    print(msg, flush=True)


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def http(url, data=None, method=None, headers=None, token=None, retries=4, timeout=600):
    hdrs = {"User-Agent": USER_AGENT}
    if token:
        hdrs["Authorization"] = "Bearer " + token
        hdrs["Accept"] = "application/vnd.github+json"
    hdrs.update(headers or {})
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                return e.code, e.read()
            err = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = e
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("HTTP failure on %s: %s" % (url, err))


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=900) as r, open(dest, "wb") as f:
                while True:
                    block = r.read(1024 * 1024)
                    if not block:
                        break
                    f.write(block)
            return
        except Exception as e:  # noqa: BLE001
            log("  download retry %d: %s" % (attempt + 1, e))
            time.sleep(10 * (attempt + 1))
    raise RuntimeError("download failed: " + url)


# ---------------------------------------------------------------- upstream list

def upstream_candidates(token):
    """Return {ref: candidate} for every stable upstream release >= MIN_VERSION."""
    cands = {}

    status, body = http(EDITION_LIST_URL)
    if status != 200:
        raise RuntimeError("edition list: HTTP %s" % status)
    text = body.decode("utf-8")
    m = re.search(r"releasesOpen\s*=\s*", text)
    entries, _ = json.JSONDecoder().raw_decode(text[m.end():])
    for e in entries:
        version, url = e.get("version", ""), e.get("zip_url")
        if not url or UNSTABLE.search(version):
            continue
        if e.get("edition"):
            ps_version, _, rev = version.partition("-")
            ref = "%s-classic-%s" % (ps_version, rev) if rev else ps_version + "-classic"
            edition = "classic"
        else:
            ps_version, ref, edition = version, version, "community"
        if vtuple(ps_version) < MIN_VERSION:
            continue
        cands[ref] = {"ref": ref, "ps_version": ps_version, "edition": edition,
                      "upstream_url": url, "published_at": e.get("published_at")}

    page = 1
    while True:
        status, body = http("%s/repos/%s/releases?per_page=100&page=%d" % (API, UPSTREAM_REPO, page), token=token)
        if status != 200:
            raise RuntimeError("upstream releases: HTTP %s" % status)
        rels = json.loads(body)
        if not rels:
            break
        for r in rels:
            tag = r["tag_name"]
            if r["prerelease"] or r["draft"] or UNSTABLE.search(tag) or vtuple(tag) < MIN_VERSION:
                continue
            zips = [a for a in r["assets"] if a["name"] == "prestashop_%s.zip" % tag]
            if not zips or tag in cands:
                continue
            cands[tag] = {"ref": tag, "ps_version": tag, "edition": "community",
                          "upstream_url": zips[0]["browser_download_url"],
                          "published_at": r.get("published_at")}
        page += 1
    return cands


# ---------------------------------------------------------------- our repository

def load_index():
    if os.path.exists(INDEX_PATH):
        with open(INDEX_PATH) as f:
            return json.load(f)
    return {"format": 1, "refs": []}


def save_index(index, repo):
    index["refs"].sort(key=lambda r: (vtuple(r["ps_version"]), r["ref"]))
    index["repository"] = repo
    index["updated_at"] = datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
    with open(INDEX_PATH, "w") as f:
        json.dump(index, f, indent=1)
        f.write("\n")


def asset_names(ref):
    return "prestashop-%s.zip" % ref, "manifest-%s.json.gz" % ref


def existing_releases(repo, token):
    out, page = {}, 1
    while True:
        status, body = http("%s/repos/%s/releases?per_page=100&page=%d" % (API, repo, page), token=token)
        if status != 200:
            raise RuntimeError("own releases: HTTP %s" % status)
        rels = json.loads(body)
        if not rels:
            return out
        for r in rels:
            out[r["tag_name"]] = r
        page += 1


def upload_asset(release, path, name, content_type, token):
    upload_url = release["upload_url"].split("{")[0]
    with open(path, "rb") as f:
        data = f.read()
    status, body = http("%s?name=%s" % (upload_url, name), data=data, method="POST", token=token,
                        headers={"Content-Type": content_type, "Content-Length": str(len(data))})
    if status != 201:
        raise RuntimeError("upload %s: HTTP %s %s" % (name, status, body[:300]))
    return json.loads(body)


def index_entry(cand, manifest, zip_asset, man_asset, man_sha256):
    return {
        "ref": cand["ref"],
        "ps_version": cand["ps_version"],
        "edition": cand["edition"],
        "published_at": cand.get("published_at"),
        "upstream_url": cand["upstream_url"],
        "file_count": manifest["file_count"],
        "zip": {"name": zip_asset["name"], "url": zip_asset["browser_download_url"],
                "size": manifest["zip_size"], "sha256": manifest["zip_sha256"]},
        "manifest": {"name": man_asset["name"], "url": man_asset["browser_download_url"],
                     "size": man_asset["size"], "sha256": man_sha256},
    }


def process(cand, repo, token, releases):
    ref = cand["ref"]
    zip_name, man_name = asset_names(ref)
    tmp = tempfile.mkdtemp(prefix="pssync-")
    zip_path, man_path = os.path.join(tmp, zip_name), os.path.join(tmp, man_name)
    try:
        log("[%s] download %s" % (ref, cand["upstream_url"]))
        download(cand["upstream_url"], zip_path)
        manifest = build_manifest.build(zip_path, ref, cand["edition"], cand["upstream_url"])
        if manifest["ps_version"] != cand["ps_version"]:
            raise RuntimeError("version mismatch: zip says %s" % manifest["ps_version"])
        build_manifest.write_manifest(manifest, man_path)
        man_sha256 = build_manifest.sha256_file(man_path)
        log("[%s] %d files, zip %d bytes" % (ref, manifest["file_count"], manifest["zip_size"]))

        release = releases.get(ref)
        if release is None:
            notes = ("Untouched copy of the official PrestaShop %s release (%s edition) and its file manifest.\n\n"
                     "- Upstream: %s\n- Zip SHA-256: `%s`\n- Files: %d\n\n"
                     "PrestaShop is distributed under OSL-3.0 / AFL-3.0; this copy is not modified."
                     % (cand["ps_version"], cand["edition"], cand["upstream_url"],
                        manifest["zip_sha256"], manifest["file_count"]))
            payload = json.dumps({"tag_name": ref, "name": "PrestaShop " + ref, "body": notes,
                                  "make_latest": "false"}).encode()
            status, body = http("%s/repos/%s/releases" % (API, repo), data=payload, method="POST", token=token,
                                headers={"Content-Type": "application/json"})
            if status != 201:
                raise RuntimeError("create release: HTTP %s %s" % (status, body[:300]))
            release = json.loads(body)
            releases[ref] = release
        present = {a["name"]: a for a in release.get("assets", [])}
        for name in (zip_name, man_name):  # replace partial uploads
            if name in present and present[name]["state"] != "uploaded":
                http(present[name]["url"], method="DELETE", token=token)
                present.pop(name)
        zip_asset = present.get(zip_name) or upload_asset(release, zip_path, zip_name, "application/zip", token)
        man_asset = present.get(man_name) or upload_asset(release, man_path, man_name, "application/gzip", token)
        return index_entry(cand, manifest, zip_asset, man_asset, man_sha256)
    finally:
        for p in (zip_path, man_path):
            if os.path.exists(p):
                os.remove(p)
        os.rmdir(tmp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="max releases to process in this run (0 = all)")
    ap.add_argument("--only", nargs="*", help="process only these refs")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        raise SystemExit("GITHUB_TOKEN and GITHUB_REPOSITORY are required")

    cands = upstream_candidates(token)
    index = load_index()
    done = {r["ref"] for r in index["refs"]}
    todo = sorted((c for r, c in cands.items() if r not in done), key=lambda c: (vtuple(c["ps_version"]), c["ref"]))
    if a.only:
        todo = [c for c in todo if c["ref"] in a.only]
    if a.limit:
        todo = todo[:a.limit]
    log("upstream: %d stable refs, indexed: %d, to process now: %d" % (len(cands), len(done), len(todo)))
    if a.dry_run:
        for c in todo:
            log("  %s  %s" % (c["ref"], c["upstream_url"]))
        return

    releases = existing_releases(repo, token)
    failures = []
    for cand in todo:
        try:
            entry = process(cand, repo, token, releases)
            index["refs"] = [r for r in index["refs"] if r["ref"] != entry["ref"]] + [entry]
            save_index(index, repo)  # saved after each ref: a crash keeps what is done
        except Exception as e:  # noqa: BLE001
            log("[%s] FAILED: %s" % (cand["ref"], e))
            failures.append(cand["ref"])
    save_index(index, repo)
    if failures:
        log("failed refs: " + ", ".join(failures))
        sys.exit(1)


if __name__ == "__main__":
    main()
