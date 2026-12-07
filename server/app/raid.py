"""Raid watch: how prices move around a raid opening (or any other game event).

"Before raid" price = median of an item's prices in the 14 days before the event. Before the
event, today's price is left out of it, so the table shows the run-up as raiders stock up.
After the event it shows what rose and by how much: what to sell now, and what to buy
before the next raid.

Events come from EVENTS in .env: "2026-12-09T23:00Z=Raids open; 2027-06-01T18:00Z=Molten Core".
"""
import datetime
import os
import re
import statistics
import time
from collections import defaultdict

from . import analysis, db

# WoW Forever: Onyxia's Lair, Hyjal Summit and Barrow Deeps open 9 Dec 2026, 3 pm PST.
DEFAULT_EVENTS = "2026-12-09T23:00Z=Raids open (Onyxia, Hyjal Summit, Barrow Deeps)"
BASELINE_HOURS = 14 * 24
MIN_BASELINE_POINTS = 3
FOCUS_AHEAD_HOURS = 14 * 24        # an upcoming event this close becomes the one Raid watch shows

# The raid basket: what raiders buy. (class, subclass) -> lowest item level that counts.
BASKET = {
    ("Consumable", "Potion"): 45, ("Consumable", "Elixir"): 45, ("Consumable", "Flask"): 0,
    ("Consumable", "Food & Drink"): 40, ("Consumable", "Item Enhancement"): 45,
    ("Consumable", "Other"): 45, ("Consumable", "Scroll"): 45,
    ("Trade Goods", "Herb"): 45, ("Trade Goods", "Elemental"): 25, ("Trade Goods", "Enchanting"): 45,
    ("Trade Goods", "Meat"): 40,
}
# By name: resistance potions at any level, and new WoW Forever items that only Wowhead knows
# (they come without a category), e.g. the Natural flasks.
BASKET_NAMES = re.compile(r"Protection Potion|\b(Flask|Elixir|Juju|Mana Oil|Wizard Oil|Sharpening Stone|"
                          r"Weightstone|Steak)\b", re.I)


def events():
    out = []
    for part in os.environ.get("EVENTS", DEFAULT_EVENTS).split(";"):
        when, _, label = part.strip().partition("=")
        if not when:
            continue
        try:
            t = datetime.datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        if t.tzinfo is None:
            t = t.replace(tzinfo=datetime.timezone.utc)
        out.append({"hour": int(t.timestamp()) // 3600, "label": label.strip() or "Event"})
    return sorted(out, key=lambda e: e["hour"])


def focus_event(now_hour=None):
    """The event Raid watch is about: one starting within two weeks, else the latest past one."""
    now_hour = int(time.time()) // 3600 if now_hour is None else now_hour
    evs = events()
    upcoming = [e for e in evs if now_hour < e["hour"] <= now_hour + FOCUS_AHEAD_HOURS]
    past = [e for e in evs if e["hour"] <= now_hour]
    return upcoming[0] if upcoming else (past[-1] if past else (evs[0] if evs else None))


def in_basket(info):
    if not info:
        return False
    level = BASKET.get((info.get("class"), info.get("subclass")))
    if level is not None and (info.get("item_level") or 0) >= level:
        return True
    if (info.get("fire_res") or 0) >= 5:                       # fire resistance gear for Onyxia
        return True
    return bool(info.get("name") and BASKET_NAMES.search(info["name"]))


def watch(house, all_items=False):
    key = ("raid", house, all_items)
    if key in analysis._cache:
        return analysis._cache[key]
    event = focus_event()
    if event is None:
        return {"event": None, "items": [], "index": []}
    e = event["hour"]
    a = analysis.analyse(house)
    names = analysis.item_names()
    with db.connect() as con:
        rows = con.execute("SELECT item, hour, min_price, quantity FROM prices "
                           "WHERE house = ? AND hour >= ? AND min_price > 0 ORDER BY hour",
                           (house, e - BASELINE_HOURS)).fetchall()
    series = defaultdict(list)
    for r in rows:
        series[r["item"]].append((r["hour"], r["min_price"], r["quantity"]))

    items, ratios = [], defaultdict(list)
    for item_key, pts in series.items():
        info = names.get(analysis.item_id_of(item_key))
        basket = in_basket(info)
        if not (basket or all_items):
            continue
        h_now, p_now, q_now = pts[-1]
        before = [p for h, p, q in pts if h < e and h != h_now]   # today's price isn't its own baseline
        after = [p for h, p, q in pts if h >= e]
        baseline = statistics.median(before) if len(before) >= MIN_BASELINE_POINTS else None
        if baseline:
            for h, p, q in pts:
                ratios[h].append(min(max(p / baseline, 0.2), 5))
        stats = a["items"].get(item_key) or {}
        items.append({
            **stats,
            "key": item_key,
            "name": stats.get("name") or (info or {}).get("name") or f"Item {item_key}",
            "price": p_now, "quantity": q_now, "last_seen": h_now, "points": stats.get("points") or len(pts),
            "baseline": round(baseline) if baseline else None,
            "change": (p_now / baseline - 1) if baseline else None,
            "peak": max(after) if after else None,
            "peak_change": (max(after) / baseline - 1) if after and baseline else None,
            "basket": basket,
            "fire_res": (info or {}).get("fire_res"),
        })
    items.sort(key=lambda i: (i["change"] is None, -(i["change"] or 0)))
    # Raid basket index: per day, how far basket items sit from their price before the raid.
    index = [(h, statistics.median(v)) for h, v in sorted(ratios.items()) if len(v) >= 3]
    result = {"event": event, "events": events(), "daily": a["daily"], "all": all_items,
              "index": index, "items": items}
    analysis._cache[key] = result
    return result
