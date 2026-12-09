# AH Ledger

Price history, deals and alerts for the WoW: Forever auction house, running on your home server.

```
Gaming PC                                         Home server
WoW + Auctionator scan the AH
WoW saves Auctionator.lua
(logout, exit or /reload)
  └─ "AH Ledger" program sees it ── HTTP ──►     AH Ledger (Docker)
                                                   ├─ SQLite: every price, forever
                                                   ├─ web page  http://<server-ip>:8077
                                                   └─ ntfy alerts to your phone
```

No extra addon and nothing scans twice: Auctionator already scans the auction house and saves
its price history. The program sends that file to the server, which keeps all of it.
Auctioneer's `Auctioneer_Stats_OverTime.lua` works too, if you use that instead.

## 1. Server (home lab)

```bash
git clone https://github.com/Rune-Philip/ah-ledger.git /opt/ah-ledger
cd /opt/ah-ledger
cp .env.example .env
nano .env          # set PUBLIC_URL to the server's internal address and NTFY_URL to your topic
docker compose up -d --build
```

Open `http://<server-ip>:8077`. It says "No data yet" until the first upload.
The database lives in `./data/`; back that folder up. Keep port 8077 on your home network only.

### Automatic updates

`deploy/auto-update.sh` checks GitHub for new code. When there is some, it rebuilds, checks that
the server answers, rolls back if it doesn't, and sends an ntfy message either way.
`.env` and `data/` are not in git, so updates never touch your settings or prices.
Run it every 5 minutes from cron (`crontab -e`):

```
*/5 * * * * /opt/ah-ledger/deploy/auto-update.sh >> /opt/ah-ledger/deploy/update.log 2>&1
```

## 2. The program (gaming PC)

1. Put the `AH Ledger` folder somewhere you can write to, e.g. your Documents (not Program Files).
   If you downloaded it as a zip: right-click the zip, Properties, tick **Unblock**, then unzip.
2. Double-click **`AH Ledger.cmd`**. The first time it:
   - searches your home network for the server (no need to know its IP; if it can't find it, it asks);
   - finds your WoW folder and `Auctionator.lua` by itself (or asks);
   - saves both in `config.json`. Delete that file to run the setup again.
3. Leave the window open while you play. It sends the prices every time WoW saves them and
   closes by itself after WoW closes. Tip: right-click `AH Ledger.cmd`, Send to, Desktop
   (create shortcut), and start it when you start WoW.

WoW only saves when you log out, exit or type `/reload`. After an AH scan, `/reload` gets the
fresh prices to the server within about 15 seconds. Everything is also logged in `ah-ledger.log`.
When it starts, the window shows which `Auctionator.lua` it watches and when WoW last saved it.
It also looks in every WoW Forever folder on the PC (WoW can be installed twice) and watches the one
WoW saved prices in most recently, or the one WoW runs from.

Prices stop at an old date? Open **Data check** on the web page. Auctionator only saves prices
when it scans the auction house (a full scan in Auctionator's tab; wait for its "Finished processing"
chat message before closing the auction house), and each realm and faction has its own auction house
in the list at the top. Auctionator's file also keeps the prices of every realm and faction you have
scanned on that WoW account, e.g. a deleted character's; the server keeps each one separate.

## What you get

| Tab | What it shows |
|---|---|
| Overview | Market index (whole AH vs usual), best time of day to buy and sell (Auctioneer only), recent uploads |
| Deals | Items 30%+ below their usual price that still profit after the 5% AH cut |
| Raid watch | Raid basket (potions, elixirs, flasks, raid food, herbs, elemental and enchanting materials, fire resistance gear) vs its price before the raid opening: what raiders stock up on before, what rose after |
| Vendor flips | Listings cheaper than what a vendor pays |
| Movers | Strongest price trends of the last one to two weeks, rising and falling |
| My items | Your watch list (leathers and hides by default) and whether now is a good time to sell |
| All items | Everything, searchable. Click any row for its price and supply chart, and every stored price |
| Data check | Whether your prices arrive: each auction house's newest day, items priced per day, what each upload held, whether it was the same file as before, and when Auctionator last did a full scan |

Alerts (ntfy) after each upload with fresh data, at most once per item every 12 hours:
new deals, and watched items selling 20%+ above usual. Thresholds are in `.env`.

The ⚙ button next to the auction house list manages the selected auction house:
- **Name** it, e.g. "PvP Horde". Auctionator names auction houses after the realm, sometimes with
  the faction added, so "PvP" alone doesn't say which side it is.
- **Only keep prices from a day on**, e.g. the day you started your current character, if another
  faction's prices got in before that.
- **Move to archive**: moves all its prices into a separate entry, e.g. "Alliance Old Data", that
  uploads never change. The auction house then starts again empty: the archived days stay out
  when Auctionator sends them again, and newer prices come in as usual.
- **Ignore** it: deletes its prices and skips it in future uploads, e.g. for a deleted character or
  test data. Ignored auction houses are listed there and can be brought back.

These settings also apply to future uploads, because Auctionator's file keeps sending its old data.
If you set `UPLOAD_TOKEN`, the page asks for it once.

## Notes

- Auctionator keeps one price per item per day: the day's lowest listing. So the server stores
  one price per day, "usual" is the median of the last 14 days (needs 4 days of an item), and
  the time-of-day chart stays empty. With Auctioneer it is per scan hour, 7 days, 6 scans.
- Auctionator counts days from 1 January 2020. If dates on the page look off by years, set
  `AUCTIONATOR_DAY0` in `.env` to the right Unix time for its day zero.
- Item names, icons, quality and vendor prices come from the
  [wow-classic-items](https://github.com/nexus-devs/wow-classic-items) database (MIT), downloaded
  when the Docker image is built. Items it doesn't have are looked up on Wowhead in the
  background, one per second, a few hundred per upload. `ITEM_LOOKUP=0` in `.env` turns that off.
  Icons load in your browser from Wowhead's image server; click an item for its Wowhead page.
- Gear with random stats ("of the Monkey") shows its suffix number in brackets, e.g. `[36]`.
- Raid watch compares against the raid opening in `EVENTS` (default: WoW Forever's raids, 9 Dec 2026,
  3 pm PST). Events show as a red dashed line on the price charts. Add later raids in `.env`.
- Prices and history are per auction house: each realm (and faction) is separate.
- The forecast is a simple trend line, not magic. Treat it as a hint.
- `tests/make_sample.py` writes fake SavedVariables files for trying the server without WoW.
