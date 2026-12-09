import datetime
import hashlib
import hmac
import logging
import os
import pathlib
import time

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import analysis, datacheck, db, itemdb, notify, raid
from .lua_parser import LuaParseError, parse_saved_variables

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ah-ledger")

STATIC = pathlib.Path(__file__).parent / "static"
MAX_UPLOAD = 200 * 1024 * 1024

app = FastAPI(title="AH Ledger")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
db.init()
itemdb.load_bundled()                               # names, icons and vendor prices
itemdb.lookup_in_background(analysis.invalidate)    # and Wowhead for any item that's missing

# Which code is running: auto-update.sh writes the git commit into version.txt before each build.
try:
    VERSION = (pathlib.Path(__file__).parent / "version.txt").read_text().strip()
except OSError:
    VERSION = "unknown"


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception):
    # A bug should say what went wrong (in JSON, which the web page and the uploader can show),
    # not just "Internal Server Error".
    log.exception("error in %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": f"Server error: {type(exc).__name__}: {exc}"})


def pick_house(house):
    if house:
        return house
    hs = analysis.houses()
    if not hs:
        raise HTTPException(404, "No data yet. Upload a SavedVariables file first.")
    return hs[0]["house"]


@app.get("/")
def index():
    # no-cache: the browser checks for a newer page every time, so updates show up right away.
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/health")
def health():
    # "app" lets the uploader recognise this server when it searches your network.
    return {"ok": True, "app": "ah-ledger", "version": VERSION}


def check_token(x_token):
    expected = os.environ.get("UPLOAD_TOKEN", "")
    if expected and not hmac.compare_digest(x_token, expected):   # empty token = open to your home network
        raise HTTPException(401, "Wrong or missing X-Token header")


@app.post("/api/upload")
async def upload(request: Request, name: str = "upload.lua", modified: int = 0,
                 x_token: str = Header(default="")):
    """modified: when WoW saved the file (Unix time). Newer uploaders send it."""
    check_token(x_token)
    body = await request.body()
    if len(body) > MAX_UPLOAD:
        raise HTTPException(413, "File too large")
    # A big Auctionator file takes a few seconds to read: do it off the web server's main loop.
    return await run_in_threadpool(_process_upload, body, name, modified)


def _process_upload(body, name, modified=0):
    started = time.time()
    try:
        # Latin-1 keeps every byte as it is: Auctionator stores binary data inside Lua strings.
        variables = parse_saved_variables(body.decode("latin-1"))
    except LuaParseError as e:
        raise HTTPException(400, f"Could not read {name}: {e}") from e
    result = db.import_saved_variables(variables, name, len(body), hashlib.sha256(body).hexdigest(),
                                       modified if modified > 0 else None, datacheck.file_times(variables))
    analysis.invalidate()
    log.info("upload %s (%.1fs): %s", name, time.time() - started, result)
    try:
        notify.after_upload()
    except Exception:          # the prices are saved by now; a broken alert mustn't fail the upload
        log.exception("alerts failed after upload %s", name)
    itemdb.lookup_in_background(analysis.invalidate)
    return result


@app.get("/api/check")
def check(house: str = ""):
    """Data check: each auction house's newest prices, prices per day, and what recent uploads held."""
    return datacheck.report(house)


@app.get("/api/houses")
def houses():
    return analysis.houses()


@app.get("/api/houses/hidden")
def hidden_houses():
    return analysis.hidden_houses()


@app.delete("/api/house")
def delete_house(house: str, x_token: str = Header(default="")):
    """Removes one auction house's prices once. A later upload can bring them back;
    POST /api/house/hidden keeps them out."""
    check_token(x_token)
    rows = db.delete_house(house)
    analysis.invalidate()
    log.info("deleted house %s (%d rows)", house, rows)
    return {"deleted_rows": rows}


@app.post("/api/house/name")
def name_house(house: str, name: str = "", x_token: str = Header(default="")):
    """Your own name for an auction house, e.g. "PvP Horde". An empty name removes it."""
    check_token(x_token)
    db.name_house(house, name.strip()[:60])
    return {"ok": True}


@app.post("/api/house/start")
def house_start(house: str, date: str = "", x_token: str = Header(default="")):
    """Keeps only prices from this date (YYYY-MM-DD, UTC) on, now and in future uploads.
    E.g. to drop days when another faction's prices got in. An empty date keeps everything again
    (the older days come back with the next upload, as Auctionator's file still has them)."""
    check_token(x_token)
    start_hour = None
    if date:
        try:
            day = datetime.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(400, "date must look like 2026-12-01")
        start_hour = int(datetime.datetime(day.year, day.month, day.day, tzinfo=datetime.timezone.utc).timestamp()) // 3600
    rows = db.set_house_start(house, start_hour)
    analysis.invalidate()
    log.info("house %s: keeping prices from %s on (%d rows deleted)", house, date or "the start", rows)
    return {"deleted_rows": rows}


@app.post("/api/house/archive")
def house_archive(house: str, name: str = "", x_token: str = Header(default="")):
    """Moves every price of an auction house into a separate archive that uploads never change,
    e.g. "Alliance Old Data". The auction house then starts again after the newest moved day,
    so older days stay out of future uploads and newer prices come in as usual."""
    check_token(x_token)
    key, rows = db.archive_house(house, name.strip()[:60])
    if key is None:
        raise HTTPException(404, f"{house} has no prices to archive")
    analysis.invalidate()
    log.info("house %s: %d prices moved to archive %s", house, rows, key)
    return {"archive": key, "moved_rows": rows}


@app.post("/api/house/hidden")
def house_hidden(house: str, hidden: bool = True, x_token: str = Header(default="")):
    """Ignores an auction house: deletes its prices and skips it in future uploads.
    hidden=false lets the next upload bring it back."""
    check_token(x_token)
    rows = db.hide_house(house, hidden)
    analysis.invalidate()
    log.info("house %s %s (%d rows deleted)", house, "ignored" if hidden else "no longer ignored", rows)
    return {"deleted_rows": rows}


@app.get("/api/overview")
def overview(house: str = ""):
    house = pick_house(house)
    a = analysis.analyse(house)
    with db.connect() as con:
        uploads = [dict(r) for r in con.execute("SELECT * FROM uploads ORDER BY id DESC LIMIT 10")]
    return {
        "house": house,
        "last_hour": a["last_hour"],
        "item_count": len(a["items"]),
        "daily": a["daily"],
        "named_items": sum(1 for it in a["items"].values() if it["named"]),
        "index": a["index"],
        "by_hour": a["by_hour"],
        "uploads": uploads,
    }


@app.get("/api/deals")
def deals(house: str = "", min_discount: float | None = None, min_profit: float | None = None):
    return analysis.deals(pick_house(house), min_discount, min_profit)


@app.get("/api/raid")
def raid_watch(house: str = "", all: bool = False):
    """Prices around the raid opening: the raid basket, or every item with all=true."""
    return raid.watch(pick_house(house), all)


@app.get("/api/events")
def events():
    """Game events (e.g. raid openings) that the price charts mark."""
    return raid.events()


@app.get("/api/vendor")
def vendor(house: str = ""):
    return analysis.vendor_flips(pick_house(house))


@app.get("/api/movers")
def movers(house: str = ""):
    return analysis.movers(pick_house(house))


@app.get("/api/watchlist")
def watchlist(house: str = ""):
    return analysis.watched(pick_house(house))


@app.get("/api/items")
def items(house: str = ""):
    return list(analysis.analyse(pick_house(house))["items"].values())


@app.get("/api/item")
def item(key: str, house: str = ""):
    house = pick_house(house)
    stats = analysis.analyse(house)["items"].get(key)
    return {"stats": stats, "history": analysis.history(house, key)}
