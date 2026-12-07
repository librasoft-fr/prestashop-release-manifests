# PrestaShop release manifests

Untouched copies of the official PrestaShop releases (1.6.1.6 and later, stable only) and the
file manifest of each one: the list of every file shipped in the release with its SHA-1 and size.

They let a tool tell which files of an installed shop are native and unmodified, and fetch the
exact release again later (for instance to rebuild a shop from a differential backup).

## Content

- `index.json`: every available reference, with the URLs and SHA-256 of its two assets.
- One GitHub release per reference, with two assets:
  - `prestashop-<ref>.zip`: the official zip, byte for byte (check `zip.sha256`);
  - `manifest-<ref>.json.gz`: the manifest.

### References

| Ref | Edition | Source |
|---|---|---|
| `1.7.8.11` | community | release zip of `PrestaShop/PrestaShop` |
| `8.2.9-classic` | classic | prestashop.com "Classic" zip (with the PrestaShop SA modules) |
| `9.2.1-classic-6.1` | classic | prestashop.com "Classic" zip, distribution revision `6.1` |

8.x versions have both a community and a classic reference: the files differ. A shop is compared
with every reference of its version and the closest one is kept.

### Manifest format

```json
{
  "format": 1,
  "ref": "1.7.8.11",
  "ps_version": "1.7.8.11",
  "edition": "community",
  "source_url": "https://github.com/PrestaShop/PrestaShop/releases/download/1.7.8.11/prestashop_1.7.8.11.zip",
  "zip_sha256": "…",
  "zip_size": 75005163,
  "file_count": 23808,
  "total_size": 123456789,
  "files": { "admin/ajax.php": ["<sha1>", 1234], "…": ["…", 0] }
}
```

Paths are relative to the shop root as shipped, **before installation**: the installer later
renames `admin/`, removes `install/` and generates configuration files (`app/config/parameters.php`,
`config/settings.inc.php`, `.htaccess`, `robots.txt`…).

## Updates

`.github/workflows/sync.yml` runs every day: it reads the official list
(`assets.prestashop3.com/dst/edition/corporate/edition_versions.js`) and the GitHub releases of
`PrestaShop/PrestaShop`, then mirrors every new stable release (`scripts/sync.py`, stdlib Python).

Run it by hand: Actions → *Sync PrestaShop releases* → *Run workflow*.
Build one manifest locally: `python3 scripts/build_manifest.py release.zip manifest.json.gz`.

## Licenses

The scripts of this repository are under the MIT license. PrestaShop itself is distributed under
the Open Software License 3.0 (core) and the Academic Free License 3.0 (modules and themes);
the mirrored zips are not modified. PrestaShop is a registered trademark of PrestaShop SA;
this repository is not affiliated with PrestaShop SA.
