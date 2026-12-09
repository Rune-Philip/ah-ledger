"""Turns raw prices into numbers you can trade on.

Prices come hourly (Auctioneer) or daily (Auctionator keeps one low price per day).
Everything is measured against the house's latest scan, not the wall clock, so an
old import still gives sensible results.
"""
import math
import os
import statistics
import time
from collections import defaultdict

from . import db

WINDOW_HOURS = 21 * 24      # history loaded for analysis
# "Usual price" = median over this many hours, trusted once an item has this many prices.
HOURLY = {"median_hours": 7 * 24, "min_points": 6}     # Auctioneer: a price every scan
DAILY = {"median_hours": 14 * 24, "min_points": 4}     # Auctionator: one price per day
AH_CUT = 0.05               # auction house takes 5% of a sale


def env_float(name, default):
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def watchlist():
    raw = os.environ.get("WATCHLIST", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def split_key(key):
    """("2318") -> (2318, ""); ("15010:23:1024") -> (15010, "23:1024"); ("gr:14188:36") -> (14188, "36")."""
    parts = str(key).split(":")
    if parts[0].isdigit():
        return int(parts[0]), ":".join(parts[1:])
    if len(parts) > 1 and parts[1].isdigit() and not parts[0].startswith("p"):   # "p:" = battle pets
        return int(parts[1]), ":".join(parts[2:])
    return None, ""


def item_id_of(key):
    return split_key(key)[0]


def _regression(points):
    """Least squares of log(price) against hour. Returns (intercept, slope) or None."""
    if len(points) < 4:
        return None
    xs = [h for h, _ in points]
    if max(xs) - min(xs) < 12:
        return None
    ys = [math.log(p) for _, p in points]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my - slope * mx, slope


_cache = {}


def invalidate():
    _cache.clear()


def houses():
    """Every auction house with prices, plus your settings for it (name, start_hour).

    Newest prices first, so the page opens on the auction house you play on now.
    """
    settings = db.house_settings()
    with db.connect() as con:
        rows = con.execute(
            """SELECT house, MIN(hour) AS first_hour, MAX(hour) AS last_hour, COUNT(DISTINCT item) AS items,
                      COUNT(DISTINCT hour) AS scans, MAX(daily) AS daily
               FROM prices GROUP BY house ORDER BY last_hour DESC, items DESC"""
        ).fetchall()
    out = []
    for r in rows:
        s = settings.get(r["house"]) or {}
        if not s.get("hidden"):
            out.append({**dict(r), "name": s.get("name"), "start_hour": s.get("start_hour"),
                        "archive_of": s.get("archive_of")})
    return out


def hidden_houses():
    return [h for h, s in db.house_settings().items() if s.get("hidden")]


def item_names():
    with db.connect() as con:
        return {r["item_id"]: dict(r) for r in con.execute("SELECT * FROM items")}


def analyse(house):
    """Per-item statistics for one house, cached until the next upload."""
    if house in _cache:
        return _cache[house]

    with db.connect() as con:
        last = con.execute("SELECT MAX(hour) FROM prices WHERE house = ?", (house,)).fetchone()[0]
        if last is None:
            return {"house": house, "last_hour": None, "daily": False, "items": {}, "index": [], "by_hour": []}
        rows = con.execute(
            "SELECT item, hour, min_price, quantity, daily FROM prices WHERE house = ? AND hour > ? ORDER BY hour",
            (house, last - WINDOW_HOURS),
        ).fetchall()
        house_daily = bool(con.execute(
            "SELECT daily FROM prices WHERE house = ? AND hour = ? LIMIT 1", (house, last)).fetchone()[0])

    series = defaultdict(list)
    hourly_hours = set()          # hours that are real scan times, for the time-of-day chart
    for r in rows:
        if not r["min_price"] or r["min_price"] <= 0:     # no real price: would break log() and ratios
            continue
        series[r["item"]].append((r["hour"], r["min_price"], r["quantity"]))
        if not r["daily"]:
            hourly_hours.add(r["hour"])

    names = item_names()
    watch = watchlist()
    items = {}
    trusted = set()
    for key, pts in series.items():
        h_now, p_now, q_now = pts[-1]
        daily = h_now not in hourly_hours
        params = DAILY if daily else HOURLY
        week = [(h, p, q) for h, p, q in pts if h > last - params["median_hours"]]
        history = [p for h, p, q in week if h < h_now]          # excludes the newest scan
        day = [p for h, p, q in week if h > last - 24]

        median7 = statistics.median(history) if history else None
        reg = _regression([(h, p) for h, p, q in week])
        trend_day = (math.exp(reg[1] * 24) - 1) if reg else None
        forecast = None
        if reg and median7:
            forecast = math.exp(reg[0] + reg[1] * (last + 24))
            forecast = min(max(forecast, median7 * 0.5), median7 * 2)  # keep guesses sane
        volatility = (statistics.pstdev(history) / statistics.fmean(history)) if len(history) >= 2 else None
        avg_qty = statistics.fmean(q for h, p, q in week[:-1]) if len(week) > 1 else None

        if median7 and len(week) >= params["min_points"]:
            trusted.add(key)

        iid, variant = split_key(key)
        info = names.get(iid, {})
        name = info.get("name") or (f"Item {iid}" if iid else f"Item {key}")
        if variant:
            name += f" [{variant}]"
        icon = info.get("icon")
        if not isinstance(icon, str) or not icon[:1].isalpha():     # the addon's icons are file numbers
            icon = None

        items[key] = {
            "key": key,
            "item_id": iid,
            "name": name,
            "named": bool(info.get("name")),
            "icon": icon,
            "quality": info.get("quality"),
            "vendor": info.get("vendor"),
            "price": p_now,
            "quantity": q_now,
            "last_seen": h_now,
            "hours_ago": last - h_now,
            "points": len(week),
            "trusted": key in trusted,
            "daily": daily,
            "median7": round(median7) if median7 else None,
            # week is empty for items not listed lately (Auctionator keeps months of days)
            "min7": min((p for h, p, q in week), default=None),
            "max7": max((p for h, p, q in week), default=None),
            "avg24": round(statistics.fmean(day)) if day else None,
            "vs_median": (p_now / median7 - 1) if median7 else None,
            "trend_day": trend_day,
            "forecast24": round(forecast) if forecast else None,
            "volatility": volatility,
            "avg_qty": round(avg_qty) if avg_qty is not None else None,
            "qty_change": (q_now / avg_qty - 1) if avg_qty else None,
            "watched": key in watch or str(iid) in watch,
        }

    # Market index: how far each trusted item sits from its own median, per scan.
    ratios_by_hour = defaultdict(list)
    for key in trusted:
        pts = series[key]
        med = statistics.median(p for _, p, _ in pts)
        for h, p, q in pts:
            ratios_by_hour[h].append(min(max(p / med, 0.2), 5))
    index = [(h, statistics.median(v)) for h, v in sorted(ratios_by_hour.items()) if len(v) >= 5]
    hod = defaultdict(list)
    for h, v in ratios_by_hour.items():
        if h in hourly_hours:                       # a daily price has no time of day
            hod[h % 24].extend(v)
    by_hour = [(h, statistics.fmean(hod[h]) if hod[h] else None, len(hod[h])) for h in range(24)]

    result = {"house": house, "last_hour": last, "daily": house_daily, "items": items,
              "index": index, "by_hour": by_hour}
    _cache[house] = result
    return result


def deals(house, min_discount=None, min_profit=None):
    """Listings far below their usual price, where reselling makes money after the AH cut."""
    min_discount = env_float("DEAL_MIN_DISCOUNT", 0.30) if min_discount is None else min_discount
    min_profit = env_float("DEAL_MIN_PROFIT", 2000) if min_profit is None else min_profit
    out = []
    for it in analyse(house)["items"].values():
        if it["hours_ago"] > 2 or not it["trusted"]:
            continue
        discount = 1 - it["price"] / it["median7"]
        profit = it["median7"] * (1 - AH_CUT) - it["price"]
        if discount >= min_discount and profit >= min_profit:
            out.append({**it, "discount": discount, "profit": round(profit)})
    return sorted(out, key=lambda d: d["profit"], reverse=True)


def vendor_flips(house, min_profit=100):
    """Listings cheaper than what a vendor pays for them. Zero risk."""
    out = []
    for it in analyse(house)["items"].values():
        if it["hours_ago"] > 2 or not it["vendor"]:
            continue
        profit = it["vendor"] - it["price"]
        if profit >= min_profit:
            out.append({**it, "profit": profit})
    return sorted(out, key=lambda d: d["profit"], reverse=True)


def movers(house, limit=25):
    """Items with the strongest 7-day trend up and down."""
    trusted = [it for it in analyse(house)["items"].values()
               if it["trend_day"] is not None and it["trusted"] and it["hours_ago"] <= 24]
    rising = sorted(trusted, key=lambda i: i["trend_day"], reverse=True)[:limit]
    falling = sorted(trusted, key=lambda i: i["trend_day"])[:limit]
    return {"rising": rising, "falling": falling}


def watched(house):
    return sorted((it for it in analyse(house)["items"].values() if it["watched"]),
                  key=lambda i: i["name"])


def history(house, key):
    with db.connect() as con:
        rows = con.execute(
            "SELECT hour, min_price, quantity, daily FROM prices WHERE house = ? AND item = ? ORDER BY hour",
            (house, key),
        ).fetchall()
    return [dict(r) for r in rows]


def house_is_fresh(house, max_age_hours=3):
    """True if the house's latest scan is recent enough to alert about.

    A daily price is filed at noon UTC of its day, so "today" can be up to ~20 hours away.
    """
    a = analyse(house)
    if a["last_hour"] is None:
        return False
    limit = 20 if a["daily"] else max_age_hours
    return abs(time.time() / 3600 - a["last_hour"]) <= limit
