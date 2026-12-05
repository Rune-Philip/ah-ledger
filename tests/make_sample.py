"""Writes fake SavedVariables files in WoW's own format, for testing the server.

  Auctioneer_Stats_OverTime.lua  hourly prices, Auctioneer's layout
  AHLedger.lua                   item names, AH Ledger addon layout
  Auctionator.lua                daily prices, packed as CBOR strings like newer Auctionator versions

Usage: python make_sample.py OUT_DIR [ITEMS]   (ITEMS > 0 adds that many random items to
Auctionator.lua, to test speed with a file as big as a real one)
"""
import math
import random
import sys
import time

random.seed(7)
out_dir = sys.argv[1] if len(sys.argv) > 1 else "."
extra_items = int(sys.argv[2]) if len(sys.argv) > 2 else 0
now = int(time.time() // 3600)
HOUSE = "Sample-Horde"

ITEMS = {  # id: (name, quality, vendor, usual price in copper)
    2934: ("Ruined Leather Scraps", 1, 3, 45), 2318: ("Light Leather", 1, 15, 140),
    783: ("Light Hide", 1, 25, 220), 2319: ("Medium Leather", 1, 25, 380),
    4232: ("Medium Hide", 1, 37, 410), 4234: ("Heavy Leather", 1, 50, 900),
    2589: ("Linen Cloth", 1, 13, 90), 2592: ("Wool Cloth", 1, 33, 260),
    2770: ("Copper Ore", 1, 5, 160), 2771: ("Tin Ore", 1, 25, 300),
    765: ("Silverleaf", 1, 10, 120), 2447: ("Peacebloom", 1, 10, 95),
    785: ("Mageroyal", 1, 13, 410), 118: ("Minor Healing Potion", 1, 5, 150),
    858: ("Lesser Healing Potion", 1, 25, 600), 6265: ("Soul Shard", 1, 0, 2000),
    15010: ("Primal Wolf Bracers", 2, 1830, 2200), 9800: ("Hulking Bands", 2, 1100, 9000),
}

hours = {}
for h in range(now - 7 * 24, now + 1):
    if h != now and random.random() > 0.35:   # you don't scan every hour
        continue
    price, count = {}, {}
    for iid, (_, _, _, base) in ITEMS.items():
        day_cycle = 1 + 0.08 * math.sin((h % 24) / 24 * 2 * math.pi)
        trend = math.exp(0.003 * (h - now)) if iid in (2318, 2319) else math.exp(-0.002 * (h - now)) if iid == 785 else 1
        p = base * day_cycle * trend * random.uniform(0.9, 1.1)
        if h == now and iid == 9800:
            p = base * 0.45          # a deal
        if h == now and iid == 15010:
            p = 1200                 # below vendor price
        if h == now and iid == 2318:
            p = base * 1.5           # light leather selling high
        price[str(iid)] = max(1, int(p))
        count[str(iid)] = random.randint(5, 400)
    price["15010:23:1024"] = 5000   # a variant key
    count["15010:23:1024"] = 1
    hours[h] = {"price": price, "count": count}


def lua(v, indent=1):
    pad = "\t" * indent
    if isinstance(v, dict):
        lines = ["{"]
        for k, val in v.items():
            key = f'["{k}"]' if isinstance(k, str) else f"[{k}]"
            lines.append(f"{pad}{key} = {lua(val, indent + 1)},")
        lines.append("\t" * (indent - 1) + "}")
        return "\n".join(lines)
    if isinstance(v, list):
        lines = ["{"] + [f"{pad}{lua(val, indent + 1)}, -- [{i}]" for i, val in enumerate(v, 1)]
        return "\n".join(lines + ["\t" * (indent - 1) + "}"])
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


with open(f"{out_dir}/Auctioneer_Stats_OverTime.lua", "w") as f:
    f.write("\nAuctioneerStatsOverTimeData = " + lua({HOUSE: hours}) + "\n")

items = {iid: {"name": n, "quality": q, "vendor": v, "class": 7, "subclass": 0, "icon": 134000}
         for iid, (n, q, v, _) in ITEMS.items()}
with open(f"{out_dir}/AHLedger.lua", "w") as f:
    f.write("\nAHLedgerDB = " + lua({"version": 1, "items": items, "prices": {},
                                         "lastSeen": {HOUSE: int(time.time())},
                                         "test": ["a \"quoted\" string", 1.5, True]}) + "\n")


# ---------- Auctionator ----------

DAY0 = 1577836800                      # Auctionator's day zero: 2020-01-01
today = (int(time.time()) - DAY0) // 86400


def cbor(v):
    """Minimal CBOR encoder. Lua strings become byte strings (major type 2), as in WoW."""
    def head(major, n):
        if n < 24:
            return bytes([major << 5 | n])
        for code, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | code]) + n.to_bytes(size, "big")
    if isinstance(v, bool):
        return b"\xf5" if v else b"\xf4"
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, float):
        import struct
        return b"\xfb" + struct.pack(">d", v)
    if isinstance(v, str):
        raw = v.encode()
        return head(2, len(raw)) + raw
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(v)


def wow_string(raw):
    """Quotes bytes the way WoW writes a string into SavedVariables."""
    esc = {0x5C: b"\\\\", 0x22: b'\\"', 0x0A: b"\\n", 0x0D: b"\\r", 0x00: b"\\000"}
    return b'"' + b"".join(esc.get(b, bytes([b])) for b in raw) + b'"'


realm = {"version": 1}
for iid, (_, _, _, base) in ITEMS.items():
    keys = [str(iid)] + ([f"gr:{iid}:36", f"gr:{iid}:7"] if iid in (15010, 9800) else [])
    for key in keys:
        h, l, a = {}, {}, {}
        for d in range(today - 16, today + 1):
            if d != today and random.random() > 0.6:   # you don't play every day
                continue
            trend = math.exp(0.04 * (d - today)) if iid in (2318, 2319) else 1
            p = base * trend * random.uniform(0.9, 1.1) * (1.3 if key.startswith("gr") else 1)
            if d == today and iid == 9800 and key == "9800":
                p = base * 0.45                          # a deal today
            h[str(d)] = max(1, int(p * 1.15))
            if random.random() < 0.6:
                l[str(d)] = max(1, int(p))
            a[str(d)] = random.randint(1, 300)
        last = str(max(int(k) for k in h))
        realm[key] = {"a": a, "l": l, "h": h, "m": l.get(last, h[last])}
# Prices whose bytes need escaping: '"', backslash, line feed, carriage return and zero bytes.
realm["7001"] = {"a": {str(today): 3}, "l": {}, "h": {str(today): 0x225C}, "m": 0x225C}
realm["7002"] = {"a": {str(today): 2}, "l": {str(today): 0x0A0D}, "h": {str(today): 70000}, "m": 0x0A0D}
for n in range(extra_items):
    days = {str(d): random.randint(100, 5_000_000) for d in range(today - 20, today + 1) if random.random() < 0.6}
    days[str(today)] = random.randint(100, 5_000_000)
    realm[f"{200000 + n}" if n % 3 else f"gr:{20000 + n}:{n % 50}"] = {
        "a": {d: random.randint(1, 500) for d in days},
        "l": {d: max(1, int(p * 0.9)) for d, p in days.items() if random.random() < 0.5},
        "h": days, "m": days[str(today)]}

with open(f"{out_dir}/Auctionator.lua", "wb") as f:
    f.write(b"\nAUCTIONATOR_PRICE_DATABASE = {\n[\"__dbversion\"] = 7,\n[\"Sample Realm\"] = "
            + wow_string(cbor(realm)) + b",\n[\"PvE\"] = " + wow_string(cbor({"version": 1})) + b",\n}\n"
            + b"AUCTIONATOR_POSTING_HISTORY = {\n[\"2318\"] = {\n{\n[\"price\"] = 877,\n"
            + b"[\"quantity\"] = 1,\n[\"time\"] = 1795890686,\n},\n},\n}\n")
print("wrote sample files:", len(hours), "Auctioneer scan hours,", len(realm) - 1, "Auctionator items")
