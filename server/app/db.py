import datetime
import json
import os
import sqlite3
import time

from . import auctionator

DB_PATH = os.environ.get("DB_PATH", "/data/ah-ledger.sqlite3")

SCHEMA = """
CREATE TABLE IF NOT EXISTS prices (
    house     TEXT    NOT NULL,   -- Auctioneer: "6931-Horde"; Auctionator: the realm name
    item      TEXT    NOT NULL,   -- item key: "2318", or "1234:12:5" / "gr:1234:5" for variants
    hour      INTEGER NOT NULL,   -- hours since 1970-01-01 UTC
    min_price INTEGER NOT NULL,   -- cheapest listing, copper per item
    quantity  INTEGER NOT NULL,   -- how many were listed
    daily     INTEGER NOT NULL DEFAULT 0,   -- 1 = one price for the whole day (Auctionator)
    PRIMARY KEY (house, item, hour)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS prices_by_hour ON prices (house, hour);

CREATE TABLE IF NOT EXISTS items (
    item_id  INTEGER PRIMARY KEY,
    name     TEXT,
    quality  INTEGER,             -- 0 poor (grey) ... 5 legendary (orange)
    vendor   INTEGER,             -- what a vendor pays, copper
    class    TEXT,                -- e.g. "Trade Goods"
    subclass TEXT,                -- e.g. "Leather"
    icon     TEXT,                -- icon name, e.g. "inv_misc_leatherscrap_03"
    source   TEXT,                -- "addon", "classic" (item database) or "wowhead"
    item_level INTEGER,
    fire_res   INTEGER            -- fire resistance on the item, for Onyxia's Lair
);

-- Wowhead lookups already tried, so a missing item isn't asked for again every upload.
CREATE TABLE IF NOT EXISTS item_lookups (
    item_id INTEGER PRIMARY KEY, tried_at INTEGER, found INTEGER
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

-- Your settings per auction house. They also apply to every future upload, because
-- Auctionator's file keeps sending its whole history.
CREATE TABLE IF NOT EXISTS house_settings (
    house      TEXT PRIMARY KEY,
    name       TEXT,                        -- your own name, e.g. "PvP Horde" for Auctionator's "PvP"
    hidden     INTEGER NOT NULL DEFAULT 0,  -- 1 = ignored: prices deleted, uploads skip it
    start_hour INTEGER                      -- prices before this are deleted and skipped
);

CREATE TABLE IF NOT EXISTS alerts_sent (
    house TEXT, item TEXT, kind TEXT, sent_at INTEGER,
    PRIMARY KEY (house, item, kind)
);

CREATE TABLE IF NOT EXISTS uploads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    received_at INTEGER, name TEXT, bytes INTEGER,
    price_rows INTEGER, item_rows INTEGER, note TEXT,
    sha256   TEXT,      -- the file's checksum: the same file sent again has the same one
    modified INTEGER,   -- when WoW saved the file (Unix time), if the uploader says
    details  TEXT       -- JSON: what was in the file per auction house, and times found in it
);
"""

UPLOAD_COLUMNS = {"sha256": "TEXT", "modified": "INTEGER", "details": "TEXT"}   # added for the data check


def connect():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init():
    with connect() as con:
        cols = {r["name"] for r in con.execute("PRAGMA table_info(prices)")}
        if cols and "daily" not in cols:      # databases made before Auctionator support
            con.execute("ALTER TABLE prices ADD COLUMN daily INTEGER NOT NULL DEFAULT 0")
        cols = {r["name"] for r in con.execute("PRAGMA table_info(items)")}
        if cols and "source" not in cols:     # databases made before the item database
            con.execute("ALTER TABLE items ADD COLUMN source TEXT")   # unknown source: may be overwritten
        for column in ("item_level", "fire_res"):  # added for Raid watch
            if cols and column not in cols:
                con.execute(f"ALTER TABLE items ADD COLUMN {column} INTEGER")
        cols = {r["name"] for r in con.execute("PRAGMA table_info(uploads)")}
        for column, kind in UPLOAD_COLUMNS.items():
            if cols and column not in cols:
                con.execute(f"ALTER TABLE uploads ADD COLUMN {column} {kind}")
        con.executescript(SCHEMA)


def text(value):
    """Uploads are read as Latin-1 so binary data survives; this turns UTF-8 text back into text."""
    if not isinstance(value, str):
        return value
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


_UPSERT = """INSERT INTO prices (house, item, hour, min_price, quantity, daily)
             VALUES (?, ?, ?, ?, ?, ?)
             ON CONFLICT (house, item, hour) DO UPDATE SET
               min_price = MIN(min_price, excluded.min_price),
               quantity  = MAX(quantity, excluded.quantity)"""


def delete_house(house):
    with connect() as con:
        n = con.execute("DELETE FROM prices WHERE house = ?", (house,)).rowcount
        con.execute("DELETE FROM alerts_sent WHERE house = ?", (house,))
    return n


def house_settings():
    with connect() as con:
        return {r["house"]: dict(r) for r in con.execute("SELECT * FROM house_settings")}


def _set(con, house, column, value):
    con.execute(f"INSERT INTO house_settings (house, {column}) VALUES (?, ?) "
                f"ON CONFLICT (house) DO UPDATE SET {column} = excluded.{column}", (house, value))


def name_house(house, name):
    with connect() as con:
        _set(con, house, "name", name or None)


def set_house_start(house, start_hour):
    """Keeps only prices from start_hour on, now and in future uploads. None keeps everything."""
    with connect() as con:
        _set(con, house, "start_hour", start_hour)
        if start_hour is None:
            return 0
        return con.execute("DELETE FROM prices WHERE house = ? AND hour < ?", (house, start_hour)).rowcount


def hide_house(house, hidden):
    """Ignores an auction house: deletes its prices and skips it in future uploads."""
    with connect() as con:
        _set(con, house, "hidden", int(bool(hidden)))
        if not hidden:
            return 0
        n = con.execute("DELETE FROM prices WHERE house = ?", (house,)).rowcount
        con.execute("DELETE FROM alerts_sent WHERE house = ?", (house,))
    return n


def _filter(settings, house, rows, hour_at):
    """Applies your settings for a house to rows about to be imported. None = house ignored."""
    s = settings.get(house) or {}
    if s.get("hidden"):
        return None
    start = s.get("start_hour")
    return rows if start is None else [r for r in rows if r[hour_at] >= start]


def _summary(source, house, rows, kept, unread=0):
    """What one auction house in the uploaded file holds, for the data check.

    rows: every price row in the file, (house, item, hour, ...); kept: how many were stored,
    None if the house is ignored; unread: item entries in the file that couldn't be read.
    """
    out = {"house": house, "source": source, "items": len({r[1] for r in rows}), "rows": len(rows),
           "kept": kept or 0, "ignored": kept is None, "unread": unread}
    if rows:
        last = max(r[2] for r in rows)
        days = {}                                  # UTC day -> items with a price that day
        for r in rows:
            days.setdefault(r[2] // 24, set()).add(r[1])
        out.update(first_hour=min(r[2] for r in rows), last_hour=last,
                   last_items=sum(1 for r in rows if r[2] == last),   # one row per item and hour
                   per_day=[[d * 24 + 12, len(items)] for d, items in sorted(days.items())[-30:]])
    return out


def _day(hour):
    d = datetime.datetime.fromtimestamp(hour * 3600, datetime.timezone.utc)
    return f"{d.day} {d:%b}"


def _price_rows(house_data):
    """Auctioneer layout: {hour: {"price": {item: copper}, "count": {item: qty}}}."""
    for hour, slot in house_data.items():
        if not isinstance(slot, dict):
            continue
        prices = slot.get("price") or {}
        counts = slot.get("count") or {}
        for item, price in prices.items():
            if not isinstance(price, (int, float)) or price <= 0:
                continue
            qty = counts.get(item, 0)
            yield int(hour), str(item), int(price), int(qty or 0)


def import_saved_variables(variables, name, size, sha256=None, modified=None, times=None):
    """Stores everything we understand from one parsed SavedVariables file.

    sha256, modified (when WoW saved the file) and times (times found inside it) are kept
    with the upload for the data check.
    """
    price_rows = 0
    item_rows = 0
    notes = []
    summaries = []

    sources = []
    if isinstance(variables.get("AuctioneerStatsOverTimeData"), dict):
        sources.append(("Auctioneer", variables["AuctioneerStatsOverTimeData"]))
    # AHLedgerDB: the AH Ledger addon. AHLedgerBridgeDB: its first version.
    bridge = variables.get("AHLedgerDB") or variables.get("AHLedgerBridgeDB")
    if isinstance(bridge, dict) and isinstance(bridge.get("prices"), dict):
        sources.append(("AH Ledger addon", bridge["prices"]))

    settings = house_settings()
    with connect() as con:
        for source, houses in sources:
            for house, house_data in houses.items():
                if not isinstance(house_data, dict):
                    continue
                house = text(str(house))
                every = [(house, text(item), hour, price, qty, 0) for hour, item, price, qty in _price_rows(house_data)]
                rows = _filter(settings, house, every, 2)
                if every:
                    summaries.append(_summary(source, house, every, None if rows is None else len(rows)))
                if rows is None:
                    continue
                con.executemany(_UPSERT, rows)
                price_rows += len(rows)
            notes.append(source)

        for realm, items in auctionator.realms(variables.get("AUCTIONATOR_PRICE_DATABASE")):
            realm = text(realm)
            if isinstance(items, str):                       # couldn't unpack this realm
                notes.append(f"Auctionator {realm}: {items}")
                summaries.append({"house": realm, "source": "Auctionator", "error": items})
                continue
            unread = []
            every = [(realm, text(item), hour, price, qty, 1)
                     for item, hour, price, qty in auctionator.price_rows(items, unread)]
            rows = _filter(settings, realm, every, 2)
            if every or unread:
                summaries.append(_summary("Auctionator", realm, every, None if rows is None else len(rows), len(unread)))
            if unread:
                notes.append(f"Auctionator {realm}: {len(unread):,} items could not be read")
            if rows is None:
                notes.append(f"Auctionator {realm}: ignored")
                continue
            if not rows:
                continue
            con.executemany(_UPSERT, rows)
            price_rows += len(rows)
            # The newest day shows right away (in the uploader's window too) whether the file is fresh.
            notes.append(f"Auctionator {realm}: {len({r[1] for r in rows}):,} items, "
                         f"newest {_day(max(r[2] for r in rows))}")

        if isinstance(bridge, dict) and isinstance(bridge.get("items"), dict):
            rows = []
            for item_id, info in bridge["items"].items():
                if not isinstance(info, dict):
                    continue
                icon = info.get("icon")                      # a file number the web page can't show
                rows.append((int(item_id), text(info.get("name")), info.get("quality"), info.get("vendor"),
                             info.get("class"), info.get("subclass"), icon if isinstance(icon, str) else None))
            con.executemany(   # read from the game itself, so it beats every other source
                """INSERT INTO items (item_id, name, quality, vendor, class, subclass, icon, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'addon')
                   ON CONFLICT (item_id) DO UPDATE SET
                     name = excluded.name, quality = excluded.quality, vendor = excluded.vendor,
                     class = excluded.class, subclass = excluded.subclass,
                     icon = COALESCE(excluded.icon, items.icon), source = 'addon'""",
                rows,
            )
            item_rows = len(rows)
            if "AH Ledger addon" not in notes:
                notes.append("AH Ledger addon (names)")

        _record_upload(con, name, size, price_rows, item_rows, ", ".join(notes) or "nothing recognised",
                       sha256, modified, {"houses": summaries, "times": times or []})
    return {"price_rows": price_rows, "item_rows": item_rows, "sources": notes}


def import_scan(scan, name, size, sha256=None, modified=None):
    """Stores one scan from the AH Ledger addon (see scan.py): each item's cheapest buyout,
    filed under the hour the scan finished, like an Auctioneer scan."""
    house, info = scan["house"], scan["info"]
    hour = scan["finished"] // 3600
    every = [(house, key, hour, price, qty, 0) for key, price, qty, *_ in scan["rows"]]
    rows = _filter(house_settings(), house, every, 2)
    summary = _summary("AH Ledger scan", house, every, None if rows is None else len(rows))
    auctions = int(info.get("auctions") or 0) if (info.get("auctions") or "").isdigit() else sum(r[3] for r in scan["rows"])
    note = f"AH Ledger scan, {info.get('realm')} {info.get('faction')}: {len(every):,} items ({auctions:,} auctions), {_day(hour)}"
    if info.get("complete") == "0":
        note += ", incomplete"
    if rows is None:
        note += ", ignored"
    with connect() as con:
        if rows:
            con.executemany(_UPSERT, rows)
        scan_info = {k: info.get(k) for k in ("id", "started", "finished", "auctions", "items", "skipped", "complete", "addon")}
        _record_upload(con, name, size, len(rows or []), 0, note, sha256, modified,
                       {"houses": [summary], "times": [{"key": "AH Ledger scan", "time": scan["finished"]}],
                        "scan": scan_info, "bad_lines": scan["bad"]})
    return {"price_rows": len(rows or []), "item_rows": 0, "sources": [note]}


def _record_upload(con, name, size, price_rows, item_rows, note, sha256, modified, details):
    # The same file sent before: e.g. WoW hasn't saved a new one since then.
    same_as = sha256 and con.execute("SELECT MIN(received_at) FROM uploads WHERE sha256 = ?",
                                     (sha256,)).fetchone()[0]
    details["same_as"] = same_as or None
    con.execute(
        "INSERT INTO uploads (received_at, name, bytes, price_rows, item_rows, note, sha256, modified, details) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (int(time.time()), name, size, price_rows, item_rows, note, sha256, modified, json.dumps(details)),
    )
