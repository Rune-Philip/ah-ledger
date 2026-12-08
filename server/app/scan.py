"""Reads the scan files of the AH Ledger addon (the AHLedger folder in "AH Ledger").

The addon scans the whole auction house and keeps each scan in its saved variables;
the AH Ledger program on the gaming PC writes each scan to Documents\\AH Ledger\\Scans
and sends it here. A scan file:

    #AHLedger scan v1;id=2026-12-08_200000;realm=PvP;faction=Horde;started=...;finished=...;auctions=...;items=...;skipped=...;complete=1;addon=1.0
    item,min_buyout,quantity,auctions,quality,name
    2318,95,240,12,1,"Light Leather"
    14188:-36,150000,1,1,2,"Cindercloth Robe of the Eagle"

Prices are copper per item (the cheapest buyout divided by its stack size). Item keys are
the item ID, plus ":suffix" for gear with a random suffix ("of the Eagle").
"""
import csv
import io
import re
import time

MAGIC = b"#AHLedger scan"
KEY = re.compile(r"\d+(:-?\d+)?")
EARLIEST = 1577836800                  # 2020


class ScanError(ValueError):
    pass


def is_scan(body):
    return body.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(MAGIC)


def _int(value, default=None):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def parse(body, now=None):
    """{"info": header fields, "house", "finished", "rows": [(key, price, qty, auctions, quality, name)], "bad"}."""
    now = time.time() if now is None else now
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("latin-1")
    lines = text.lstrip(" \t\r\n").splitlines()
    head = lines[0][len(MAGIC):].strip() if lines else ""
    info = {}
    for part in head.split(";")[1:]:
        k, _, v = part.partition("=")
        info[k.strip()] = v.strip()
    realm, faction = info.get("realm"), info.get("faction")
    if not realm or not faction:
        raise ScanError("the scan doesn't say which realm and faction it is from")

    finished = _int(info.get("finished")) or _int(info.get("started"))
    if not finished or not EARLIEST <= finished <= now + 2 * 86400:
        raise ScanError(f"the scan's time ({info.get('finished')}) is not a date")

    rows, bad = [], 0
    for row in csv.reader(lines[1:]):
        if not row or row[0] == "item":
            continue
        key = row[0].strip()
        price, qty = _int(row[1] if len(row) > 1 else None), _int(row[2] if len(row) > 2 else None, 0)
        if not KEY.fullmatch(key) or not price or price <= 0:
            bad += 1
            continue
        rows.append((key, price, qty, _int(row[3] if len(row) > 3 else None, 0),
                     _int(row[4] if len(row) > 4 else None), row[5] if len(row) > 5 else ""))
    return {"info": info, "house": f"{realm} {faction} (scan)", "finished": finished, "rows": rows, "bad": bad}
