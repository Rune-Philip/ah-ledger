# AH Ledger
# Sends your auction house prices (Auctionator, or Auctioneer) to your AH Ledger home server.
# Start it when you play (double-click "AH Ledger.cmd"). It sends the prices every time WoW
# saves them (logout, exit or /reload) and closes by itself after WoW closes.
# To run the first-time setup again, delete config.json next to this file.

$Port       = 8077
# The SavedVariables files that hold prices. Auctionator first: that is the one you use.
$PriceFiles = @("Auctionator.lua", "Auctioneer_Stats_OverTime.lua")
$ConfigFile = Join-Path $PSScriptRoot "config.json"
$LogFile    = Join-Path $PSScriptRoot "ah-ledger.log"
$sent       = @{}

function Say($text, $color = "Gray") {
    $line = "$(Get-Date -Format 'HH:mm:ss')  $text"
    Write-Host $line -ForegroundColor $color
    try { Add-Content -Path $LogFile -Value "$(Get-Date -Format 'yyyy-MM-dd') $line" } catch {}
}

# ---------- Finding the server ----------

function Test-Server($url) {
    try {
        $r = Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 3
        return ($r.app -eq "ah-ledger")
    } catch {
        return $false
    }
}

# Knocks on port 8077 of every address on your home network at once, then asks the ones
# that answer whether they are the AH Ledger server.
function Find-Server {
    $networks = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -match '^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)' } |
        ForEach-Object { ($_.IPAddress -split '\.')[0..2] -join '.' } |
        Sort-Object -Unique
    foreach ($net in $networks) {
        Say "Searching $net.1 - $net.254 for your server..."
        $tries = foreach ($i in 1..254) {
            $client = New-Object System.Net.Sockets.TcpClient
            [pscustomobject]@{ Address = "$net.$i"; Client = $client; Task = $client.ConnectAsync("$net.$i", $Port) }
        }
        Start-Sleep -Milliseconds 1500
        $open = @($tries | Where-Object { $_.Task.Status -eq "RanToCompletion" } | ForEach-Object { $_.Address })
        foreach ($t in $tries) { try { $t.Client.Dispose() } catch {} }
        foreach ($address in $open) {
            $url = "http://${address}:$Port"
            if (Test-Server $url) { return $url }
        }
    }
    return $null
}

# ---------- Finding WoW ----------

function Find-PriceFiles($wowPath) {
    @(foreach ($name in $PriceFiles) {
        Get-ChildItem -Path (Join-Path $wowPath "WTF\Account\*\SavedVariables\$name") -File -ErrorAction SilentlyContinue
    })
}

# Folders WoW may be installed in.
function Get-WowRoots {
    $roots = New-Object System.Collections.Generic.List[string]
    foreach ($key in 'HKLM:\SOFTWARE\WOW6432Node\Blizzard Entertainment\World of Warcraft',
                     'HKLM:\SOFTWARE\Blizzard Entertainment\World of Warcraft') {
        try {
            $p = (Get-ItemProperty -Path $key -ErrorAction Stop).InstallPath
            if ($p) { $roots.Add((Split-Path $p.TrimEnd('\'))) }
        } catch {}
    }
    foreach ($drive in (Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue)) {
        foreach ($sub in "Program Files (x86)\World of Warcraft", "Program Files\World of Warcraft",
                         "World of Warcraft", "Games\World of Warcraft", "Battle.net\World of Warcraft",
                         "Blizzard\World of Warcraft") {
            $roots.Add((Join-Path $drive.Root $sub))
        }
    }
    return $roots
}

# Returns the game folder that has a price file, e.g. ...\World of Warcraft\_forever_
function Find-WowFolder {
    $roots = @(Get-WowRoots)
    foreach ($game in "_forever_", "_*_") {
        foreach ($root in $roots) {
            if (-not (Test-Path -LiteralPath $root)) { continue }
            foreach ($name in $PriceFiles) {
                $hit = Get-ChildItem -Path (Join-Path $root "$game\WTF\Account\*\SavedVariables\$name") -File -ErrorAction SilentlyContinue |
                       Select-Object -First 1
                if ($hit) { return $hit.Directory.Parent.Parent.Parent.Parent.FullName }
            }
        }
    }
    return $null
}

# The folder set up, plus every WoW Forever folder on this PC (WoW can be installed more than once).
function Find-GameFolders {
    $seen = @{}
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($g in @($cfg.WowPath) + @(Get-WowRoots | ForEach-Object { "$($_.TrimEnd('\'))\_forever_" })) {
        if (-not $g) { continue }
        $g = $g.TrimEnd('\')
        if ($seen.ContainsKey($g)) { continue }
        $seen[$g] = $true
        if (Test-Path -LiteralPath "$g\WTF") { $out.Add($g) }
    }
    return $out
}

# Watch another game folder from now on.
function Switch-WowFolder($game, $why) {
    Say "$why Watching $game from now on." "Yellow"
    $cfg.WowPath = $game
    Save-Config $cfg
}

# WoW = any program running from the game folder, whatever the game's .exe is called.
function Get-Wow {
    $folder = $cfg.WowPath.TrimEnd('\') + '\'
    @(Get-Process -ErrorAction SilentlyContinue |
      Where-Object { $_.Path -and $_.Path.StartsWith($folder, [StringComparison]::OrdinalIgnoreCase) })
}

# A WoW running from another folder than the one we watch, e.g. after WoW was moved or reinstalled.
function Find-OtherWow {
    $folder = $cfg.WowPath.TrimEnd('\') + '\'
    Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -like "Wow*" -and $_.Path -and
                       -not $_.Path.StartsWith($folder, [StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Split-Path $_.Path } | Select-Object -First 1
}

# ---------- Settings ----------

function Save-Config($c) {
    $c | ConvertTo-Json | Set-Content -Path $ConfigFile -Encoding UTF8
}

function Read-ServerAddress {
    while ($true) {
        Write-Host ""
        Write-Host "Type your server's address, e.g. 192.168.1.50"
        Write-Host "(On the server, the command  hostname -I  shows it.)"
        $in = (Read-Host "Server address").Trim().TrimEnd('/')
        if (-not $in) { continue }
        if ($in -notmatch '^https?://') { $in = "http://$in" }
        if ($in -notmatch ':\d+$') { $in = "${in}:$Port" }
        if (Test-Server $in) { Say "Connected to $in" "Green"; return $in }
        Write-Host "No AH Ledger server answered at $in." -ForegroundColor Red
        if ((Read-Host "Use this address anyway, e.g. because the server isn't running yet? (y/n)") -match '^[yYjJ]') { return $in }
    }
}

function Start-Setup {
    Write-Host ""
    Write-Host "First-time setup" -ForegroundColor Yellow
    $server = Find-Server
    if ($server) { Say "Found your server at $server" "Green" }
    else { Write-Host "Couldn't find the server on your network by myself." -ForegroundColor Yellow; $server = Read-ServerAddress }

    $wow = Find-WowFolder
    if ($wow) { Say "Found WoW with auction house prices in $wow" "Green" }
    while (-not $wow) {
        Write-Host ""
        Write-Host "Couldn't find Auctionator's price file (Auctionator.lua)." -ForegroundColor Yellow
        Write-Host "Open the auction house in WoW and let Auctionator scan, type /reload, and try again,"
        Write-Host "or paste your World of Warcraft folder, e.g. C:\Program Files (x86)\World of Warcraft\_forever_"
        $in = (Read-Host "WoW folder").Trim().Trim('"').TrimEnd('\')
        if (Test-Path -LiteralPath (Join-Path $in "WTF")) { $wow = $in }
        elseif (Test-Path -LiteralPath (Join-Path $in "_forever_\WTF")) { $wow = Join-Path $in "_forever_" }
        else { Write-Host "That folder has no WTF folder inside it." -ForegroundColor Red }
    }

    $c = [pscustomobject]@{ Server = $server; WowPath = $wow; Token = "" }
    Save-Config $c
    return $c
}

# ---------- Sending ----------

function Send-File($file) {
    $headers = @{}
    if ($cfg.Token) { $headers["X-Token"] = $cfg.Token }
    # e.g. "1234567#1/Auctionator.lua": which WoW account folder the file came from
    $name = [uri]::EscapeDataString("$($file.Directory.Parent.Name)/$($file.Name)")
    $mb = [math]::Round($file.Length / 1MB, 1)
    # When WoW saved the file: the server's Data check page shows it.
    $modified = ([DateTimeOffset]$file.LastWriteTimeUtc).ToUnixTimeSeconds()
    Say "Sending $($file.Name) ($mb MB, saved by WoW $($file.LastWriteTime.ToString('ddd d MMM HH:mm')))..."
    try {
        # Sent as raw bytes: Auctionator packs its prices as binary data inside the file.
        $r = Invoke-RestMethod -Method Post -Uri "$($cfg.Server)/api/upload?name=$name&modified=$modified" -Headers $headers `
             -InFile $file.FullName -ContentType "application/octet-stream" -TimeoutSec 300
        $what = ($r.sources -join ", ")
        if (-not $what) { $what = "no prices found in it" }
        Say ("Sent to server: {0:N0} prices ({1})" -f $r.price_rows, $what) "Green"
        return $true
    } catch {
        $err = $_
        $code = 0
        if ($err.Exception.Response) { $code = [int]$err.Exception.Response.StatusCode }
        # The server explains errors as {"detail": "..."}; show that rather than just the code.
        $detail = ""
        if ($err.ErrorDetails -and $err.ErrorDetails.Message) {
            try { $detail = ($err.ErrorDetails.Message | ConvertFrom-Json).detail } catch { $detail = $err.ErrorDetails.Message }
        }
        if ($code -eq 401) {
            Write-Host "The server wants a password (UPLOAD_TOKEN in its .env file)." -ForegroundColor Yellow
            $cfg.Token = Read-Host "Password"
            Save-Config $cfg
            return (Send-File $file)
        }
        Say "Could not send: $($err.Exception.Message)" "Red"
        if ($detail) { Say "Server says: $detail" "Red" }
        if (-not (Test-Server $cfg.Server)) {
            $found = Find-Server   # the server may have a new address
            if ($found -and $found -ne $cfg.Server) {
                Say "Server moved to $found" "Yellow"
                $cfg.Server = $found
                Save-Config $cfg
                return (Send-File $file)
            }
        }
        return $false
    }
}

$retryAt = Get-Date
function Send-Changed {
    if ((Get-Date) -lt $script:retryAt) { return }
    foreach ($f in (Find-PriceFiles $cfg.WowPath)) {
        $stamp = $f.LastWriteTimeUtc.Ticks
        if ($sent[$f.FullName] -eq $stamp) { continue }
        Start-Sleep -Seconds 3   # let WoW finish writing
        if (Send-File $f) {
            $sent[$f.FullName] = $stamp
        } else {
            $script:retryAt = (Get-Date).AddSeconds(60)
            Say "Trying again in a minute."
            return
        }
    }
}

# ---------- Main ----------

$Host.UI.RawUI.WindowTitle = "AH Ledger"
Write-Host "AH Ledger - sends your auction house prices to your home server" -ForegroundColor Yellow

$cfg = $null
if (Test-Path $ConfigFile) {
    try { $cfg = Get-Content $ConfigFile -Raw | ConvertFrom-Json } catch {}
}
if (-not $cfg -or -not $cfg.Server -or -not $cfg.WowPath) { $cfg = Start-Setup }
if (-not ($cfg.PSObject.Properties.Name -contains "Token")) { $cfg | Add-Member Token "" }

Say "Server: $($cfg.Server)"
Say "WoW:    $($cfg.WowPath)"
# An earlier version installed an AH Ledger scanning addon. It's no longer used: remove it,
# and its files next to this program. Only folders that hold its AHLedger.toc are touched.
foreach ($old in (Join-Path $cfg.WowPath "Interface\AddOns\AHLedger"), (Join-Path $PSScriptRoot "AHLedger")) {
    $toc = Join-Path $old "AHLedger.toc"
    if (-not (Test-Path -LiteralPath $toc)) { continue }
    if (-not (Select-String -LiteralPath $toc -SimpleMatch "## Title: AH Ledger" -Quiet)) { continue }
    try {
        Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction Stop
        Say "Removed the old AH Ledger addon: $old" "Yellow"
    } catch {
        Say "Could not remove $old ($($_.Exception.Message)). Delete that folder yourself." "Yellow"
    }
}
$oldCmd = Join-Path $PSScriptRoot "Upload scans.cmd"
if ((Test-Path -LiteralPath $oldCmd) -and (Select-String -LiteralPath $oldCmd -SimpleMatch "-Scans" -Quiet)) {
    Remove-Item -LiteralPath $oldCmd -Force -ErrorAction SilentlyContinue
}
# Your prices may be saved in another WoW folder than the one set up, e.g. when WoW is installed
# twice: list every price file found, and watch the folder WoW saved one in most recently.
$all = @(foreach ($g in (Find-GameFolders)) { Find-PriceFiles $g }) | Sort-Object LastWriteTimeUtc -Descending
if (@($all).Count -gt 1) {
    foreach ($f in $all) { Say "Found $($f.FullName), saved by WoW $($f.LastWriteTime.ToString('ddd d MMM HH:mm'))" }
}
$newest = @($all) | Select-Object -First 1
if ($newest) {
    $game = $newest.Directory.Parent.Parent.Parent.Parent.FullName
    if ($game.TrimEnd('\') -ne $cfg.WowPath.TrimEnd('\')) {
        Switch-WowFolder $game "WoW saved prices more recently in another folder."
    }
}
$files = @(Find-PriceFiles $cfg.WowPath)
foreach ($f in $files) {
    Say "Watching $($f.Directory.Parent.Name)\$($f.Name), last saved by WoW $($f.LastWriteTime.ToString('ddd d MMM HH:mm'))"
}
if ($files.Count -eq 0) {
    Say "No Auctionator.lua in this WoW folder yet. Scan the auction house in WoW and type /reload." "Yellow"
}

Send-Changed   # anything WoW saved since last time

if ((Get-Wow).Count -eq 0) {
    Say "Waiting for World of Warcraft to start..."
    $warned = $false
    while ((Get-Wow).Count -eq 0) {
        $other = if ($warned) { $null } else { Find-OtherWow }
        # WoW Forever running from another folder (e.g. a second install): that's where you play.
        if ($other -and (Split-Path $other -Leaf) -eq "_forever_" -and (Test-Path -LiteralPath (Join-Path $other "WTF"))) {
            Switch-WowFolder $other "WoW is running from another folder."
            Send-Changed
            break
        }
        if ($other) {
            Say "WoW is running from $other, but AH Ledger watches $($cfg.WowPath)." "Yellow"
            Say "If that is the game you play: close this window, delete config.json next to AH Ledger.cmd and start it again." "Yellow"
            $warned = $true
        }
        Start-Sleep -Seconds 5
    }
}
Say "WoW is running. Prices are sent every time WoW saves them (logout, exit or /reload)." "Cyan"
while ((Get-Wow).Count -gt 0) {
    Send-Changed
    Start-Sleep -Seconds 10
}

Say "WoW closed. Sending the last prices..."
Start-Sleep -Seconds 5
$retryAt = Get-Date
Send-Changed
Say "All done. This window closes in 15 seconds." "Green"
Start-Sleep -Seconds 15
