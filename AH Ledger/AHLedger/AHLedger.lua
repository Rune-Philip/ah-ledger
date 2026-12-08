-- AH Ledger: scans the auction house for your AH Ledger home server.
--
-- Open the auction house, press "Scan auction house" and keep the auction house open until the
-- bar is full. Then press "Save" (it reloads your UI, which makes WoW write the scan to disk).
-- The AH Ledger program on your PC copies every scan to Documents\AH Ledger\Scans and sends it
-- to your server.
--
-- Addons can't write files themselves: scans are kept in AHLedgerScans (WoW saves it in
-- WTF\Account\<account>\SavedVariables\AHLedger.lua). Each scan is a list of lines that is
-- exactly the CSV file the program writes:
--   #AHLedger scan v1;id=...;realm=...;faction=...;started=...;finished=...;auctions=...;items=...
--   item,min_buyout,quantity,auctions,quality,name
--   2318,95,240,12,1,"Light Leather"
-- item is the item number, or "number:suffix" for gear with a random suffix ("of the Bear").
-- min_buyout is the cheapest buyout per single item, in copper.

local ADDON = ...
local MAX_SCANS = 20          -- scans kept in the saved file; the oldest is dropped
local COOLDOWN = 15 * 60      -- the auction house allows one full scan per 15 minutes
local ANSWER_TIMEOUT = 120    -- seconds to wait for the auction house to send every auction
local ITEM_WAIT = 20          -- seconds to wait for item info the game hasn't loaded yet
local BATCH = 400             -- auctions read per frame, so the game doesn't freeze

local scan                    -- the scan in progress, or nil
local ui                      -- the panel next to the auction house
local ahOpen = false
local unsaved = 0             -- scans finished since the last reload
local ticker

local function fmt(n)
  n = math.floor(n + 0.5)
  return BreakUpLargeNumbers and BreakUpLargeNumbers(n) or tostring(n)
end

local function say(text)
  print("|cfff2c14eAH Ledger:|r " .. text)
end

local function cooldownLeft()
  local last = AHLedgerState and AHLedgerState.lastScan
  if not last then return 0 end
  return math.max(0, COOLDOWN - (time() - last))
end

-- Values in the first line must not contain the separators.
local function clean(value)
  return (tostring(value or ""):gsub("[;=,\r\n]", " "))
end

local function csvName(name)
  if not name or name == "" then return "" end
  return '"' .. (name:gsub('"', '""')) .. '"'
end

-- "14188" or "14188:-36" for gear with a random suffix. A link looks like
-- item:itemID:enchant:gem1:gem2:gem3:gem4:suffixID:...
local function itemKey(link, itemID)
  if link then
    local id, suffix = link:match("item:(%d+):[^:]*:[^:]*:[^:]*:[^:]*:[^:]*:([^:|]*)")
    if id then
      suffix = tonumber(suffix)
      if suffix and suffix ~= 0 then return id .. ":" .. suffix end
      return id
    end
  end
  return tostring(itemID)
end

---------------------------------------------------------------------------------------------
-- The panel

local function setStatus(text, progress)
  if not ui then return end
  if text then ui.text:SetText(text) end
  if progress then ui.bar:SetValue(progress) end
end

local function updateButtons()
  if not ui then return end
  local wait = cooldownLeft()
  if scan then
    ui.button:Disable()
    ui.button:SetText("Scanning...")
  elseif not ahOpen then
    ui.button:Disable()
    ui.button:SetText("Open the auction house")
  elseif wait > 0 then
    ui.button:Disable()
    ui.button:SetText(("Next scan in %d:%02d"):format(math.floor(wait / 60), wait % 60))
  else
    ui.button:Enable()
    ui.button:SetText("Scan auction house")
  end
  if unsaved > 0 and not scan then ui.save:Show() else ui.save:Hide() end
end

local startScan    -- defined below

local function createPanel()
  local f = CreateFrame("Frame", "AHLedgerPanel", UIParent, "BackdropTemplate")
  f:SetSize(250, 170)
  f:SetFrameStrata("HIGH")
  f:SetBackdrop({
    bgFile = "Interface\\Tooltips\\UI-Tooltip-Background",
    edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
    tile = true, tileSize = 16, edgeSize = 16,
    insets = { left = 4, right = 4, top = 4, bottom = 4 },
  })
  f:SetBackdropColor(0.08, 0.07, 0.05, 0.95)
  f:SetBackdropBorderColor(0.95, 0.76, 0.31)

  local title = f:CreateFontString(nil, "OVERLAY", "GameFontNormal")
  title:SetPoint("TOPLEFT", 12, -10)
  title:SetText("AH Ledger")

  local button = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
  button:SetSize(226, 24)
  button:SetPoint("TOP", 0, -30)
  button:SetScript("OnClick", function() startScan() end)

  local bar = CreateFrame("StatusBar", nil, f)
  bar:SetSize(226, 12)
  bar:SetPoint("TOP", button, "BOTTOM", 0, -8)
  bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
  bar:SetStatusBarColor(0.95, 0.76, 0.31)
  bar:SetMinMaxValues(0, 1)
  bar:SetValue(0)
  local back = bar:CreateTexture(nil, "BACKGROUND")
  back:SetAllPoints()
  back:SetColorTexture(0, 0, 0, 0.6)

  local text = f:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  text:SetPoint("TOPLEFT", bar, "BOTTOMLEFT", 0, -6)
  text:SetWidth(226)
  text:SetJustifyH("LEFT")
  text:SetJustifyV("TOP")

  local save = CreateFrame("Button", nil, f, "UIPanelButtonTemplate")
  save:SetSize(226, 22)
  save:SetPoint("BOTTOM", 0, 10)
  save:SetText("Save scan (reloads your UI)")
  save:SetScript("OnClick", function() ReloadUI() end)
  save:Hide()

  f:Hide()
  return { frame = f, button = button, bar = bar, text = text, save = save }
end

local function showPanel()
  if not ui then ui = createPanel() end
  local f = ui.frame
  f:ClearAllPoints()
  if AuctionHouseFrame then
    f:SetPoint("TOPLEFT", AuctionHouseFrame, "TOPRIGHT", 4, 0)
  else
    f:SetPoint("CENTER", UIParent, "CENTER", 350, 150)
  end
  if not scan then
    if unsaved > 0 then
      setStatus("Scan done. Press Save, or log out, to write it to disk for the AH Ledger program.", 1)
    else
      setStatus("Scans every auction on this auction house. Takes a minute or two: keep the auction house open until the bar is full.", 0)
    end
  end
  f:Show()
  updateButtons()
  if not ticker then ticker = C_Timer.NewTicker(1, updateButtons) end
end

local function hidePanel()
  if ticker then ticker:Cancel(); ticker = nil end
  if ui then ui.frame:Hide() end
end

---------------------------------------------------------------------------------------------
-- Scanning: ask the auction house for every auction at once (a "replicate" scan), read them
-- a few hundred per frame, wait for item info the game hasn't loaded yet, then save.

local driver = CreateFrame("Frame")   -- runs the scan, a bit every frame
driver:Hide()
local events = CreateFrame("Frame")

local function record(info, index)
  local count, quality, buyout, itemID = info[3], info[4], info[10], info[17]
  if not itemID or not count or count <= 0 then return end
  local key = itemKey(C_AuctionHouse.GetReplicateItemLink(index), itemID)
  local e = scan.items[key]
  if not e then
    e = { qty = 0, auctions = 0, quality = quality }
    scan.items[key] = e
  end
  e.qty = e.qty + count
  e.auctions = e.auctions + 1
  if info[1] and info[1] ~= "" then e.name = info[1] end
  if buyout and buyout > 0 then                      -- bid-only auctions have no buyout price
    local unit = buyout / count
    if not e.min or unit < e.min then e.min = unit end
  end
  scan.auctions = scan.auctions + 1
end

-- incomplete: the auction house closed while some items were still loading, so those are missing.
local function finish(ok, reason, incomplete)
  driver:Hide()
  events:UnregisterEvent("REPLICATE_ITEM_LIST_UPDATE")
  local s = scan
  scan = nil
  if not ok then
    setStatus(reason, 0)
    say(reason)
    updateButtons()
    return
  end
  local lines = { "", "item,min_buyout,quantity,auctions,quality,name" }
  local priced = 0
  for key, e in pairs(s.items) do
    if e.min then
      priced = priced + 1
      lines[#lines + 1] = ("%s,%.0f,%.0f,%.0f,%.0f,%s"):format(key, e.min, e.qty, e.auctions, e.quality or -1, csvName(e.name))
    end
  end
  lines[1] = ("#AHLedger scan v1;id=%s;realm=%s;faction=%s;started=%.0f;finished=%.0f;auctions=%.0f;items=%.0f;skipped=%.0f;complete=%d;addon=1.0"):format(
    date("%Y-%m-%d_%H%M%S", s.started), clean(GetRealmName()), clean(UnitFactionGroup("player") or "Neutral"),
    s.started, time(), s.auctions, priced, s.skipped, incomplete and 0 or 1)
  AHLedgerScans = AHLedgerScans or {}
  table.insert(AHLedgerScans, lines)
  while #AHLedgerScans > MAX_SCANS do table.remove(AHLedgerScans, 1) end
  unsaved = unsaved + 1
  local done = ("Done: %s auctions, %s items with a buyout price."):format(fmt(s.auctions), fmt(priced))
  setStatus(done .. " Press Save, or log out, to write it to disk for the AH Ledger program.", 1)
  say(done .. " Press Save next to the auction house, or type /reload.")
  updateButtons()
end

driver:SetScript("OnUpdate", function()
  if not scan then driver:Hide(); return end
  local now = GetTime()

  if scan.phase == "asking" then
    local waited = now - scan.askedAt
    if waited > ANSWER_TIMEOUT then
      finish(false, "No answer from the auction house. It allows one full scan per 15 minutes for all addons together (Auctionator's full scan counts too). Try again later.")
    else
      setStatus(("Asking the auction house for every auction... %d s"):format(math.floor(waited)), 0.05)
    end

  elseif scan.phase == "reading" then
    local last = math.min(scan.nextIndex + BATCH - 1, scan.total - 1)
    for i = scan.nextIndex, last do
      local info = { C_AuctionHouse.GetReplicateItemInfo(i) }
      local itemID = info[17]
      if itemID and C_Item.DoesItemExistByID(itemID) then
        if info[18] then
          record(info, i)
        else                                         -- not loaded yet: ask for it, read it later
          scan.waiting[i] = itemID
          scan.waitingCount = scan.waitingCount + 1
          if not scan.requested[itemID] then
            scan.requested[itemID] = true
            C_Item.RequestLoadItemDataByID(itemID)
          end
        end
      else
        scan.skipped = scan.skipped + 1              -- Blizzard sometimes sends empty entries
      end
    end
    scan.nextIndex = last + 1
    setStatus(("Reading auctions: %s / %s"):format(fmt(scan.nextIndex), fmt(scan.total)),
              0.1 + 0.8 * scan.nextIndex / scan.total)
    if scan.nextIndex >= scan.total then
      scan.phase = "items"
      scan.itemsSince = now
      scan.nextCheck = now
    end

  elseif scan.phase == "items" then
    if now >= scan.nextCheck then
      scan.nextCheck = now + 0.5
      local asked = {}
      for i, itemID in pairs(scan.waiting) do
        local info = { C_AuctionHouse.GetReplicateItemInfo(i) }
        if info[18] then
          record(info, i)
          scan.waiting[i] = nil
          scan.waitingCount = scan.waitingCount - 1
        elseif not asked[itemID] then
          asked[itemID] = true
          C_Item.RequestLoadItemDataByID(itemID)
        end
      end
      if scan.waitingCount <= 0 or now - scan.itemsSince > ITEM_WAIT then
        for i in pairs(scan.waiting) do            -- still not loaded: keep them, by item number
          record({ C_AuctionHouse.GetReplicateItemInfo(i) }, i)
        end
        finish(true)
      else
        setStatus(("Loading item info: %s left"):format(fmt(scan.waitingCount)), 0.92)
      end
    end
  end
end)

startScan = function()
  if scan then return end
  if not ahOpen then
    say("Open the auction house first.")
    return
  end
  if not (C_AuctionHouse and C_AuctionHouse.ReplicateItems) then
    setStatus("This version of WoW has no full auction house scan.", 0)
    return
  end
  local wait = cooldownLeft()
  if wait > 0 then
    setStatus(("The auction house allows one full scan every 15 minutes. Next one in %d:%02d."):format(math.floor(wait / 60), wait % 60))
    return
  end
  AHLedgerState.lastScan = time()
  scan = {
    phase = "asking", started = time(), askedAt = GetTime(),
    items = {}, auctions = 0, skipped = 0,
    waiting = {}, waitingCount = 0, requested = {},
  }
  events:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
  C_AuctionHouse.ReplicateItems()
  driver:Show()
  setStatus("Asking the auction house for every auction...", 0.05)
  updateButtons()
end

events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("AUCTION_HOUSE_SHOW")
events:RegisterEvent("AUCTION_HOUSE_CLOSED")
events:SetScript("OnEvent", function(self, event, arg1)
  if event == "ADDON_LOADED" then
    if arg1 == ADDON then
      AHLedgerScans = AHLedgerScans or {}
      AHLedgerState = AHLedgerState or {}
    end

  elseif event == "AUCTION_HOUSE_SHOW" then
    ahOpen = true
    showPanel()

  elseif event == "AUCTION_HOUSE_CLOSED" then
    ahOpen = false
    if scan then
      if scan.phase == "items" then                   -- every auction is read: keep the scan
        finish(true, nil, scan.waitingCount > 0)
      else
        finish(false, "The auction house was closed before the scan was done. Keep it open until the bar is full.")
      end
    end
    hidePanel()

  elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
    self:UnregisterEvent("REPLICATE_ITEM_LIST_UPDATE")
    if scan and scan.phase == "asking" then
      scan.total = C_AuctionHouse.GetNumReplicateItems() or 0
      if scan.total == 0 then
        finish(false, "The auction house sent no auctions. Try again in 15 minutes.")
        return
      end
      scan.phase = "reading"
      scan.nextIndex = 0                              -- replicate entries are numbered from 0
    end
  end
end)

SLASH_AHLEDGER1 = "/ahledger"
SLASH_AHLEDGER2 = "/ahl"
SlashCmdList.AHLEDGER = function(msg)
  if (msg or ""):lower():match("scan") then
    startScan()
  else
    local n = AHLedgerScans and #AHLedgerScans or 0
    say(("%d scan(s) kept for the AH Ledger program. Open the auction house and press Scan, or type /ahl scan."):format(n))
  end
end
