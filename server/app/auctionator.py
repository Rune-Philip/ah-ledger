"""Reads Auctionator's price database (AUCTIONATOR_PRICE_DATABASE in Auctionator.lua).

Layout, per realm:
    {item key: {"m": latest price,
                "h": {day: highest of the day's cheapest-listing prices},
                "l": {day: lowest of them, only stored when lower than "h"},
                "a": {day: most listed that day}}}
Item keys are "2318" for plain items, or "gr:14188:36" style keys for gear variants.
Days count from Auctionator's day zero, 1 January 2020. Prices are copper per item.

Newer Auctionator versions store each realm as one CBOR string instead of a Lua table;
both forms are handled. Auctionator keeps one price per item per day (the day's low), so
every day becomes one row at noon UTC of that day.
"""
import base64
import math
import os
import zlib

from . import cbor

DAY0 = int(os.environ.get("AUCTIONATOR_DAY0", 1577836800))   # 2020-01-01 00:00 UTC


def day_hour(day):
    """Hour index (hours since 1970) we file an Auctionator day under: noon of that day."""
    return (DAY0 + int(day) * 86400) // 3600 + 12


def hour_day(hour):
    return (hour * 3600 - DAY0) // 86400


def _decode_blob(text):
    """A realm stored as a string: plain CBOR, maybe compressed, maybe base64."""
    raw = text.encode("latin-1", errors="replace")
    attempts = [raw]
    try:
        attempts.append(base64.b64decode(raw, validate=True))
    except ValueError:
        pass
    errors = []
    for data in attempts:
        candidates = [data]
        for wbits in (47, -15):              # zlib/gzip, then raw deflate
            try:
                candidates.append(zlib.decompress(data, wbits))
            except zlib.error:
                pass
        for c in candidates:
            if c and (c[0] >> 5) == 5:        # a CBOR map
                try:
                    return cbor.loads(c)
                except cbor.CBORError as e:
                    errors.append(str(e))
    raise ValueError("could not read a packed Auctionator realm" + (f" ({errors[0]})" if errors else ""))


def _days(table):
    """{day: number} with integer days, from a dict with string or number keys."""
    out = {}
    if isinstance(table, dict):
        for k, v in table.items():
            try:
                day = int(k)
            except (TypeError, ValueError):
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                out[day] = v
    return out


def realms(database):
    """Yields (realm, item table) for every realm in AUCTIONATOR_PRICE_DATABASE.

    A realm that can't be read is yielded with its error as a string instead of a table.
    """
    if not isinstance(database, dict):
        return
    for realm, value in database.items():
        if str(realm).startswith("__"):          # "__dbversion"
            continue
        if isinstance(value, str):
            try:
                value = _decode_blob(value)
            except ValueError as e:
                yield str(realm), str(e)
                continue
        if isinstance(value, dict):
            yield str(realm), value


def _entry(value):
    """One item's price table. Some Auctionator versions packed each item into its own CBOR string
    (and current ones only unpack those for the realm you log in on), so unpack those too."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value:
        return None
    # The bytes came back as text: Latin-1 from the Lua file, UTF-8 or Latin-1 from the CBOR decoder.
    for encoding in ("latin-1", "utf-8"):
        try:
            raw = value.encode(encoding)
        except UnicodeEncodeError:
            continue
        if raw and (raw[0] >> 5) == 5:            # a CBOR map
            try:
                data = cbor.loads(raw)
            except cbor.CBORError:
                continue
            if isinstance(data, dict):
                return data
    return None


def price_rows(items, unread=None):
    """Yields (item key, hour, daily low, quantity) for every day of every item.

    unread: a list; item entries that can't be read are appended to it (for the data check).
    """
    for key, entry in items.items():
        if isinstance(entry, (int, float)) or entry is None:
            continue                              # e.g. "version": 2
        table = _entry(entry)
        if table is None:
            if unread is not None:
                unread.append(key)
            continue
        entry = table
        high, low, avail = _days(entry.get("h")), _days(entry.get("l")), _days(entry.get("a"))
        for day in high.keys() | low.keys():
            prices = [round(p) for p in (high.get(day), low.get(day)) if p is not None and p >= 1]
            if not prices:
                continue
            yield str(key), day_hour(day), min(prices), max(int(avail.get(day) or 0), 0)
