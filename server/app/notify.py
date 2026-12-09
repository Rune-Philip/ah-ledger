import logging
import os
import time
import urllib.request

from . import analysis, db

log = logging.getLogger("ah-ledger")

RESEND_HOURS = 12       # don't repeat the same alert for the same item sooner than this


def gold(copper):
    copper = int(round(copper or 0))
    g, rest = divmod(abs(copper), 10000)
    s, c = divmod(rest, 100)
    sign = "-" if copper < 0 else ""
    if g:
        return f"{sign}{g}g {s}s"
    if s:
        return f"{sign}{s}s {c}c"
    return f"{sign}{c}c"


def send(title, message, priority="default", tags="moneybag"):
    url = os.environ.get("NTFY_URL", "").strip()
    if not url:
        return False
    headers = {"Title": title, "Priority": priority, "Tags": tags}
    public = os.environ.get("PUBLIC_URL", "").strip()
    if public:
        headers["Click"] = public
    token = os.environ.get("NTFY_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=message.encode("utf-8"), headers=headers, method="POST")
    try:
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception as e:  # noqa: BLE001 - a failed alert must never break an upload
        log.warning("ntfy failed: %s", e)
        return False


def _fresh_only(con, house, rows, kind):
    """Drops items we already alerted about recently, and records the rest."""
    now = int(time.time())
    out = []
    for r in rows:
        prev = con.execute("SELECT sent_at FROM alerts_sent WHERE house=? AND item=? AND kind=?",
                           (house, r["key"], kind)).fetchone()
        if prev and now - prev[0] < RESEND_HOURS * 3600:
            continue
        out.append(r)
    return out


def _mark(con, house, rows, kind):
    now = int(time.time())
    con.executemany(
        "INSERT INTO alerts_sent (house, item, kind, sent_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (house, item, kind) DO UPDATE SET sent_at = excluded.sent_at",
        [(house, r["key"], kind, now) for r in rows],
    )


def after_upload():
    """Sends alerts for houses with a fresh scan. Called after every upload."""
    if os.environ.get("ALERTS", "1") == "0":
        return
    sell_above = analysis.env_float("SELL_SIGNAL", 0.20)
    for h in analysis.houses():
        house = h["house"]
        if h.get("archive_of") or not analysis.house_is_fresh(house):   # archives never get new prices
            continue
        where = h.get("name") or house.split("-", 1)[-1]
        with db.connect() as con:
            deals = _fresh_only(con, house, analysis.deals(house)[:5], "deal")
            flips = _fresh_only(con, house, analysis.vendor_flips(house)[:5], "vendor")
            sells = [it for it in analysis.watched(house)
                     if it["hours_ago"] <= 2 and it["vs_median"] is not None and it["vs_median"] >= sell_above]
            sells = _fresh_only(con, house, sells, "sell")

            if deals:
                lines = [f"{d['name']}: {gold(d['price'])} (usually {gold(d['median7'])}), "
                         f"~{gold(d['profit'])} profit" for d in deals]
                if send(f"Deals on the {where} AH", "\n".join(lines), "high", "moneybag,chart_with_upwards_trend"):
                    _mark(con, house, deals, "deal")
            if flips:
                lines = [f"{d['name']}: buy {gold(d['price'])}, vendor pays {gold(d['vendor'])}" for d in flips]
                if send(f"Vendor flips on the {where} AH", "\n".join(lines), "default", "moneybag"):
                    _mark(con, house, flips, "vendor")
            if sells:
                lines = [f"{s['name']}: {gold(s['price'])}, {s['vs_median'] * 100:+.0f}% vs usual {gold(s['median7'])}"
                         for s in sells]
                if send(f"Good time to sell ({where} AH)", "\n".join(lines), "default", "scales"):
                    _mark(con, house, sells, "sell")
