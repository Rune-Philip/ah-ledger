"""Item names, icons, quality and vendor prices.

Three sources, best first:
  1. "addon":   the AH Ledger addon, read from the game itself. Never overwritten.
  2. "classic": the item database downloaded when the Docker image was built (fetch_items.py).
  3. "wowhead": items missing from both are looked up on Wowhead in the background,
                slowly (one per second), and each one only once a week at most.
"""
import gzip
import json
import logging
import os
import pathlib
import threading
import time
import urllib.error
import urllib.request

from . import db

log = logging.getLogger("ah-ledger")

ITEMDB_PATH = pathlib.Path(os.environ.get(
    "ITEMDB_PATH", pathlib.Path(__file__).resolve().parent.parent / "vendor" / "itemdb.json.gz"))
# dataEnv=4 is WoW Classic on Wowhead. Settable in .env in case Wowhead changes it.
LOOKUP_URL = os.environ.get("ITEM_LOOKUP_URL", "https://nether.wowhead.com/tooltip/item/{id}?dataEnv=4&locale=0")
LOOKUPS_PER_RUN = 300
RETRY_AFTER = 7 * 86400

_UPSERT = """INSERT INTO items (item_id, name, quality, vendor, class, subclass, icon, source, item_level, fire_res)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
             ON CONFLICT (item_id) DO UPDATE SET
               name = excluded.name, quality = excluded.quality,
               vendor = COALESCE(excluded.vendor, items.vendor),
               class = COALESCE(excluded.class, items.class),
               subclass = COALESCE(excluded.subclass, items.subclass),
               icon = COALESCE(excluded.icon, items.icon), source = excluded.source,
               item_level = COALESCE(excluded.item_level, items.item_level),
               fire_res = COALESCE(excluded.fire_res, items.fire_res)
             WHERE items.source IS NOT 'addon'"""


def load_bundled():
    """Copies the downloaded item database into SQLite, once per new file."""
    try:
        stat = ITEMDB_PATH.stat()
    except OSError:
        log.warning("no item database at %s: item names come only from Wowhead lookups", ITEMDB_PATH)
        return 0
    stamp = f"{stat.st_size}:{int(stat.st_mtime)}"
    with db.connect() as con:
        row = con.execute("SELECT value FROM meta WHERE key = 'itemdb'").fetchone()
        if row and row[0] == stamp:
            return 0
        with gzip.open(ITEMDB_PATH, "rt", encoding="utf-8") as f:
            rows = json.load(f)
        rows = [(list(r) + [None] * 9)[:9] for r in rows]     # older files have fewer columns
        con.executemany(_UPSERT, [(iid, name, quality, vendor, cls, sub, icon, "classic", level, fire)
                                  for iid, name, icon, quality, vendor, cls, sub, level, fire in rows])
        con.execute("INSERT INTO meta (key, value) VALUES ('itemdb', ?) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (stamp,))
    log.info("item database: %d items loaded", len(rows))
    return len(rows)


def missing_ids():
    """Item IDs with prices but no name, not looked up lately."""
    from .analysis import item_id_of
    now = int(time.time())
    with db.connect() as con:
        ids = {item_id_of(r[0]) for r in con.execute("SELECT DISTINCT item FROM prices")}
        named = {r[0] for r in con.execute("SELECT item_id FROM items WHERE name IS NOT NULL")}
        tried = {r[0] for r in con.execute("SELECT item_id FROM item_lookups WHERE tried_at > ?",
                                           (now - RETRY_AFTER,))}
    return sorted(i for i in ids - named - tried if i)


def fetch(item_id):
    """(name, quality, icon) from Wowhead, or None if Wowhead doesn't know the item."""
    req = urllib.request.Request(LOOKUP_URL.format(id=item_id),
                                 headers={"User-Agent": "AH-Ledger (personal auction house tracker)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    name = data.get("name") if isinstance(data, dict) else None
    if not name or not isinstance(name, str):
        return None
    quality = data.get("quality")
    icon = data.get("icon")
    return (name, quality if isinstance(quality, int) else None,
            icon.lower() if isinstance(icon, str) and icon else None)


_running = threading.Lock()


def lookup_missing(on_found=None):
    """Looks up nameless items on Wowhead. Safe to call often: only one run at a time."""
    if os.environ.get("ITEM_LOOKUP", "1") == "0" or not _running.acquire(blocking=False):
        return
    try:
        ids = missing_ids()[:LOOKUPS_PER_RUN]
        if not ids:
            return
        log.info("looking up %d item names on Wowhead", len(ids))
        found = 0
        for n, item_id in enumerate(ids):
            if n:
                time.sleep(1)                      # be polite
            try:
                info = fetch(item_id)
            except Exception as e:                 # offline, blocked, Wowhead changed: try again later
                log.warning("Wowhead lookup stopped at item %d: %s", item_id, e)
                break
            with db.connect() as con:
                con.execute("INSERT INTO item_lookups (item_id, tried_at, found) VALUES (?, ?, ?) "
                            "ON CONFLICT (item_id) DO UPDATE SET tried_at = excluded.tried_at, found = excluded.found",
                            (item_id, int(time.time()), int(info is not None)))
                if info:
                    name, quality, icon = info
                    con.execute(_UPSERT, (item_id, name, quality, None, None, None, icon, "wowhead", None, None))
                    found += 1
        log.info("Wowhead: %d of %d names found", found, len(ids))
        if found and on_found:
            on_found()
    finally:
        _running.release()


def lookup_in_background(on_found=None):
    threading.Thread(target=lookup_missing, args=(on_found,), daemon=True).start()
