-- Runs the AH Ledger addon against a simulated auction house, outside WoW.
-- Usage: lua5.1 tests/addon_sim.lua "AH Ledger/AHLedger/AHLedger.lua" OUT.lua
-- Writes the saved variables to OUT.lua the way WoW does, for testing the uploader and server.
local addonPath, outPath = arg[1], arg[2]
local clock, epoch = 1000, 1796760000
function GetTime() return clock end
function time() return epoch + math.floor(clock - 1000) end
date = os.date
print = print

-- Frames: just enough of WoW's widget API.
local frames, Frame = {}, {}
Frame.__index = function(t, k) return rawget(Frame, k) or function() end end
local function newFrame(template)
  local f = setmetatable({ events = {}, scripts = {}, shown = true, template = template }, Frame)
  frames[#frames + 1] = f
  return f
end
function Frame:RegisterEvent(e) self.events[e] = true end
function Frame:UnregisterEvent(e) self.events[e] = nil end
function Frame:SetScript(name, fn) self.scripts[name] = fn end
function Frame:Show() self.shown = true end
function Frame:Hide() self.shown = false end
function Frame:IsShown() return self.shown end
function Frame:SetText(t) self.text = t end
function Frame:GetText() return self.text end
function Frame:SetValue(v) self.value = v end
function Frame:Enable() self.enabled = true end
function Frame:Disable() self.enabled = false end
function Frame:CreateFontString() return newFrame("FontString") end
function Frame:CreateTexture() return newFrame("Texture") end
function CreateFrame(kind, name, parent, template)
  local f = newFrame(template or kind)
  if name then _G[name] = f end
  return f
end
UIParent, AuctionHouseFrame = newFrame(), newFrame()
SlashCmdList = {}
function ReloadUI() print("  (ReloadUI)") end
function GetRealmName() return "PvP" end
function UnitFactionGroup() return "Horde" end
function BreakUpLargeNumbers(n) return tostring(n) end
local tickers = {}
C_Timer = { NewTicker = function(_, fn) local t = { Cancel = function(self) self.dead = true end }; return t end }

-- The simulated auction house.
local auctions, loaded, loadAt = {}, {}, {}
local function add(id, name, count, buyout, quality, link)
  auctions[#auctions + 1] = { id = id, name = name, count = count, buyout = buyout, quality = quality,
                              link = link or ("|cffffffff|Hitem:" .. id .. ":0:0:0:0:0:0:0:0:0:0:0:0|h[" .. name .. "]|h|r") }
end
for n = 1, 3000 do                       -- 300 items, 10 auctions each, stacks of 1-20
  local id = 2000 + n % 300
  add(id, "Item " .. id, 1 + n % 20, (100 + (n * 37) % 900) * (1 + n % 20), 1)
end
add(14188, "Cindercloth Robe of the Eagle", 1, 150000, 2,
    "|cff1eff00|Hitem:14188:0:0:0:0:0:-36:0:0:0:0:0:0|h[Cindercloth Robe of the Eagle]|h|r")
add(14188, "Cindercloth Robe of the Monkey", 1, 90000, 2,
    "|cff1eff00|Hitem:14188:0:0:0:0:0:-12:0:0:0:0:0:0|h[Cindercloth Robe of the Monkey]|h|r")
add(9999, 'Jaina\'s "Best", Ale', 5, 500, 1)
add(8888, "Bid Only Thing", 1, 0, 1)    -- no buyout: counted, but has no price
add(0, "", 1, 100, 1)                    -- an empty entry, as Blizzard sometimes sends
add(7777, "Never Loads", 2, 2000, 1)     -- item info never arrives
for i, a in ipairs(auctions) do if i % 5 ~= 0 and a.id ~= 7777 then loaded[a.id] = true end end
C_AuctionHouse = {
  ReplicateItems = function() end,
  GetNumReplicateItems = function() return #auctions end,
  GetReplicateItemInfo = function(i)
    local a = auctions[i + 1]
    local all = loaded[a.id] or false
    return all and a.name or nil, 1, a.count, a.quality, true, 10, "", 0, 0, a.buyout, 0, nil, nil, nil, nil, 0, a.id, all
  end,
  GetReplicateItemLink = function(i) local a = auctions[i + 1]; return loaded[a.id] and a.link or nil end,
}
C_Item = {
  DoesItemExistByID = function(id) return id ~= 0 end,
  RequestLoadItemDataByID = function(id) if id ~= 7777 then loadAt[id] = loadAt[id] or clock + 0.7 end end,
}

local function fire(event, ...)
  for _, f in ipairs(frames) do
    if f.events[event] and f.scripts.OnEvent then f.scripts.OnEvent(f, event, ...) end
  end
end
local function tick(seconds)
  local stop = clock + seconds
  while clock < stop do
    clock = clock + 0.05
    for id, at in pairs(loadAt) do if clock >= at then loaded[id] = true; loadAt[id] = nil end end
    for _, f in ipairs(frames) do
      if f.shown and f.scripts.OnUpdate then f.scripts.OnUpdate(f, 0.05) end
    end
  end
end
local function find(template, nth)
  local n = 0
  for _, f in ipairs(frames) do
    if f.template == template then n = n + 1; if n == (nth or 1) then return f end end
  end
end
local function status() local s = find("FontString", 2); return s and s.text end

assert(loadfile(addonPath))("AHLedger")
fire("ADDON_LOADED", "AHLedger")
fire("AUCTION_HOUSE_SHOW")
local scanButton, saveButton = find("UIPanelButtonTemplate", 1), find("UIPanelButtonTemplate", 2)
print("open:   ", scanButton.text, scanButton.enabled, "|", status())

print("-- 1. a full scan")
scanButton.scripts.OnClick()
tick(3); print("asking: ", status())
fire("REPLICATE_ITEM_LIST_UPDATE")
tick(0.2); print("reading:", status())
local guard = 0
while not (status() or ""):match("^Done") and not (status() or ""):match("^Scan done") and guard < 2000 do tick(0.5); guard = guard + 1 end
print("done:   ", status(), "| save shown:", saveButton.shown, "| button:", scanButton.text, scanButton.enabled)
assert(#AHLedgerScans == 1, "one scan saved")
local lines = AHLedgerScans[1]
print("header: ", lines[1]); print("columns:", lines[2]); print("rows:   ", #lines - 2)
for _, l in ipairs(lines) do if l:match("^14188") or l:match("^9999") or l:match("^7777") or l:match("^8888") then print("        ", l) end end
assert(AHLedgerState.lastScan, "cooldown recorded")

print("-- 2. closing the auction house while reading")
AHLedgerState.lastScan = nil
scanButton.scripts.OnClick(); fire("REPLICATE_ITEM_LIST_UPDATE"); tick(0.1)
fire("AUCTION_HOUSE_CLOSED"); print("closed: ", status()); assert(#AHLedgerScans == 1)

print("-- 3. closing the auction house while item info is still loading: kept, marked incomplete")
clock = clock + 900
fire("AUCTION_HOUSE_SHOW"); AHLedgerState.lastScan = nil
scanButton.scripts.OnClick(); fire("REPLICATE_ITEM_LIST_UPDATE")
guard = 0
while not (status() or ""):match("^Loading item info") and guard < 200 do tick(0.1); guard = guard + 1 end
print("loading:", status())
fire("AUCTION_HOUSE_CLOSED"); assert(#AHLedgerScans == 2, "scan kept")
print("header: ", AHLedgerScans[2][1])
assert(AHLedgerScans[1][1]:match("complete=1;") and AHLedgerScans[2][1]:match("complete=0;"))
assert(AHLedgerScans[1][1]:match("items=304;"), "items = items with a buyout price")

print("-- 4. no answer from the auction house")
fire("AUCTION_HOUSE_SHOW"); AHLedgerState.lastScan = nil
scanButton.scripts.OnClick(); tick(125); print("timeout:", status()); assert(#AHLedgerScans == 2)
print("button: ", scanButton.text, scanButton.enabled)

print("-- 5. slash command and cooldown")
SlashCmdList.AHLEDGER("scan"); print("again:  ", status())

-- Save like WoW does: tabs, -- [n] after list entries, \" and \\ escaped.
local function q(s) return '"' .. s:gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("\n", "\\n") .. '"' end
local out = { "", "AHLedgerScans = {" }
for i, scan in ipairs(AHLedgerScans) do
  out[#out + 1] = "\t{"
  for j, l in ipairs(scan) do out[#out + 1] = "\t\t" .. q(l) .. ", -- [" .. j .. "]" end
  out[#out + 1] = "\t}, -- [" .. i .. "]"
end
out[#out + 1] = "}"
out[#out + 1] = "AHLedgerState = {"
out[#out + 1] = '\t["lastScan"] = ' .. AHLedgerState.lastScan .. ","
out[#out + 1] = "}"
local f = io.open(outPath, "w"); f:write(table.concat(out, "\n") .. "\n"); f:close()
print("wrote", outPath)
