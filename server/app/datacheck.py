"""Data check: what each upload held and how fresh each auction house's prices are.

Answers "are my prices imported right?" with facts from the files themselves: the newest
day per auction house, whether an upload was just the same file again, and the times
saved inside it (e.g. when Auctionator last did a full scan).
"""
import json
import re
import time

from . import auctionator, db

# Price tables are huge and hold no useful times: skip them.
SKIP = {"AUCTIONATOR_PRICE_DATABASE", "AuctioneerStatsOverTimeData", "AHLedgerDB", "AHLedgerBridgeDB"}
TIME_KEY = re.compile(r"time|scan|date|last", re.I)
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,40}")
EARLIEST = 1577836800                  # 2020: anything older isn't a time from this game
MAX_TIMES = 8


def file_times(variables, now=None):
    """Times saved in a SavedVariables file, newest first, one per kind of entry.

    E.g. AUCTIONATOR_SAVEDVARS.TimeOfLastGetAllScan: when Auctionator last did a full scan.
    Item numbers and other changing keys in a path become "*", so a posting history with
    thousands of entries gives one line with its newest time.
    """
    now = time.time() if now is None else now
    best, budget = {}, [500_000]

    def walk(node, path):
        for k, v in node.items():
            budget[0] -= 1
            if budget[0] < 0:
                return
            k = str(k)
            p = path + (k if NAME.fullmatch(k) else "*",)
            if isinstance(v, dict):
                if len(p) < 6:
                    walk(v, p)
            elif (isinstance(v, (int, float)) and not isinstance(v, bool) and TIME_KEY.search(k)
                  and EARLIEST <= v <= now + 2 * 86400):
                key = ".".join(p)
                best[key] = max(best.get(key, 0), int(v))

    walk({k: v for k, v in variables.items() if k not in SKIP}, ())
    return [{"key": k, "time": t} for k, t in sorted(best.items(), key=lambda kv: -kv[1])][:MAX_TIMES]


def report(house=""):
    settings = db.house_settings()
    with db.connect() as con:
        houses = [dict(r) for r in con.execute(
            """SELECT house, MIN(hour) AS first_hour, MAX(hour) AS last_hour, COUNT(DISTINCT item) AS items,
                      COUNT(DISTINCT hour / 24) AS days, MAX(daily) AS daily
               FROM prices GROUP BY house ORDER BY last_hour DESC, items DESC""")]
        for h in houses:
            h["last_items"] = con.execute("SELECT COUNT(*) FROM prices WHERE house = ? AND hour = ?",
                                          (h["house"], h["last_hour"])).fetchone()[0]
            s = settings.get(h["house"]) or {}
            h["name"], h["start_hour"], h["archive_of"] = s.get("name"), s.get("start_hour"), s.get("archive_of")
        if not house and houses:
            house = houses[0]["house"]
        # Items with a price per day (UTC) over the house's last 60 days: gaps are days without a scan.
        last = next((h["last_hour"] for h in houses if h["house"] == house), None)
        days = [] if last is None else [list(r) for r in con.execute(
            """SELECT hour / 24 * 24 + 12, COUNT(DISTINCT item), SUM(quantity) FROM prices
               WHERE house = ? AND hour > ? GROUP BY hour / 24 ORDER BY 1""", (house, last - 60 * 24))]
        uploads = []
        for r in con.execute("SELECT * FROM uploads ORDER BY id DESC LIMIT 20"):
            u = dict(r)
            u.pop("sha256", None)
            try:
                u["details"] = json.loads(u["details"]) if u.get("details") else None
            except ValueError:
                u["details"] = None
            uploads.append(u)
    hidden = [{"house": k, "name": s.get("name")} for k, s in settings.items() if s.get("hidden")]
    return {"now": int(time.time()), "day0": auctionator.DAY0, "house": house, "houses": houses,
            "hidden": hidden, "days": days, "uploads": uploads}
