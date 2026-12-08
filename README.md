# AH Ledger

Price history, deals and alerts for the WoW: Forever auction house, running on your home server.

```
Gaming PC                                         Home server
AH Ledger addon: Scan button at the AH
Save (/reload): WoW writes AHLedger.lua
  └─ "AH Ledger" program copies each scan to
     Documents\AH Ledger\Scans ── HTTP ──►         AH Ledger (Docker)
                                                   ├─ SQLite: every price, forever
                                                   ├─ web page  http://<server-ip>:8077
                                                   └─ ntfy alerts to your phone
```

The AH Ledger addon scans the whole auction house in one go and records every item's cheapest
buyout. The program copies each scan to your Documents folder as a CSV file and sends it to the
server, which keeps all of it. Auctionator's `Auctionator.lua` (or Auctioneer's
`Auctioneer_Stats_OverTime.lua`) is sent too, if you have it.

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
   - finds your WoW Forever folder by itself (or asks);
   - saves both in `config.json`. Delete that file to run the setup again;
   - installs the AH Ledger addon in WoW (and updates it whenever the program has a newer one).
     Restart WoW once after that, so it loads.
3. Leave the window open while you play. It sends the prices every time WoW saves them and
   closes by itself after WoW closes. Tip: right-click `AH Ledger.cmd`, Send to, Desktop
   (create shortcut), and start it when you start WoW.

WoW only saves when you log out, exit or type `/reload`. After an AH scan, `/reload` gets the
fresh prices to the server within about 15 seconds. Everything is also logged in `ah-ledger.log`.
When it starts, the window shows which files it watches and when WoW last saved them.

## 3. Scanning with the AH Ledger addon

1. In WoW, open the auction house. The AH Ledger panel appears next to it.
2. Press **Scan auction house** and keep the auction house open until the bar is full
   (a minute or two). It asks for every auction at once, reads them, then waits for item info.
3. Press **Save** (it reloads your UI, which makes WoW write the scan to disk).
4. Double-click **`Upload scans.cmd`**: it copies new scans to `Documents\AH Ledger\Scans`
   (one CSV file per scan) and sends the ones the server doesn't have yet. `AH Ledger.cmd`, if
   it's running, does the same by itself.

The auction house allows one full scan per 15 minutes, for all addons together: Auctionator's
full scan counts too. The addon keeps the last 20 scans; `Documents\AH Ledger\Scans` keeps them
all, and `sent-scans.txt` next to it lists the ones already sent.

Scans go into their own auction house on the web page, e.g. "PvP Horde (scan)": realm and faction
come from the character that scanned, so they never mix with Auctionator's prices. A scan file:

```
#AHLedger scan v1;id=2026-12-08_200000;realm=PvP;faction=Horde;started=…;finished=…;auctions=…;items=…;skipped=…;complete=1;addon=1.0
item,min_buyout,quantity,auctions,quality,name
2318,95,240,12,1,"Light Leather"
14188:-36,150000,1,1,2,"Cindercloth Robe of the Eagle"
```

`min_buyout` is copper per single item; `quantity` is how many are listed; `item` is the item
number, plus the random suffix for gear "of the Eagle". `complete=0` means the auction house was
closed while item info was still loading, so some items may be missing.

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
| Data check | Whether your prices arrive: each auction house's newest day, items priced per day, what each upload held, whether it was the same file as before, and when the last scan was |

Alerts (ntfy) after each upload with fresh data, at most once per item every 12 hours:
new deals, and watched items selling 20%+ above usual. Thresholds are in `.env`.

The ⚙ button next to the auction house list manages the selected auction house:
- **Name** it, e.g. "PvP Horde". Auctionator names auction houses after the realm, sometimes with
  the faction added, so "PvP" alone doesn't say which side it is.
- **Only keep prices from a day on**, e.g. the day you started your current character, if another
  faction's prices got in before that.
- **Ignore** it: deletes its prices and skips it in future uploads, e.g. for a deleted character or
  test data. Ignored auction houses are listed there and can be brought back.

These settings also apply to future uploads, because Auctionator's file keeps sending its old data.
If you set `UPLOAD_TOKEN`, the page asks for it once.

## Notes

- Scans from the addon (and Auctioneer) are stored per scan hour: "usual" is the median of the
  last 7 days and needs 6 scans of an item. Auctionator keeps one price per item per day (the
  day's lowest listing), so for its prices "usual" is the median of the last 14 days (needs 4 days)
  and the time-of-day chart stays empty.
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
  `lua5.1 tests/addon_sim.lua "AH Ledger/AHLedger/AHLedger.lua" out.lua` runs the addon against a
  simulated auction house and writes its saved variables the way WoW does.
