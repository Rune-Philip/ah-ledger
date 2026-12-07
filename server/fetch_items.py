"""Downloads item names, icons, quality and vendor prices while the Docker image is built.

Source: the wow-classic-items npm package (MIT, https://github.com/nexus-devs/wow-classic-items),
about 38,000 Classic items. Refused unless it matches the checksum of the official package.
Writes a small itemdb.json.gz:
[[item id, name, icon, quality, vendor sell price, class, subclass, item level, fire resistance], ...].

Never fails the build: without it the server still works, it just shows item numbers.
"""
import gzip
import hashlib
import io
import json
import pathlib
import re
import sys
import tarfile
import urllib.request

URL = "https://registry.npmjs.org/wow-classic-items/-/wow-classic-items-2.0.1.tgz"
SHA256 = "4f83219e231475b3a603955da710e6de6251c94bf2e703cbcee7f8b6ff56dc71"
QUALITY = {"Poor": 0, "Common": 1, "Uncommon": 2, "Rare": 3, "Epic": 4, "Legendary": 5, "Artifact": 6}
FIRE_RES = re.compile(r"\+(\d+) Fire Resistance")


def fire_res(item):
    """Fire resistance from the tooltip, e.g. "+10 Fire Resistance" (Onyxia's Lair wants it)."""
    found = [int(m.group(1)) for t in item.get("tooltip") or [] for m in FIRE_RES.finditer(t.get("label") or "")]
    return max(found, default=0) or None


def build(target):
    data = urllib.request.urlopen(URL, timeout=300).read()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("download does not match the expected checksum; refusing to use it")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        items = json.load(tar.extractfile("package/data/json/data.json"))
        license_text = tar.extractfile("package/LICENSE.md").read()
    rows = [[i["itemId"], i.get("name"), i.get("icon"), QUALITY.get(i.get("quality")),
             i.get("sellPrice") or None, i.get("class"), i.get("subclass"), i.get("itemLevel"), fire_res(i)]
            for i in items if isinstance(i.get("itemId"), int) and i.get("name")]
    target.mkdir(parents=True, exist_ok=True)
    with gzip.open(target / "itemdb.json.gz", "wt", encoding="utf-8") as f:
        json.dump(rows, f, separators=(",", ":"), ensure_ascii=False)
    (target / "wow-classic-items-LICENSE.md").write_bytes(license_text)
    return len(rows)


if __name__ == "__main__":
    target = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "vendor")
    try:
        print(f"Item database: {build(target):,} items saved in {target}")
    except Exception as e:      # names are nice to have; don't break the build over them
        print(f"WARNING: no item database ({e}). The web page will show item numbers.")
