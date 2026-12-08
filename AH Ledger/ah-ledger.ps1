# AH Ledger
# Sends your auction house prices to your AH Ledger home server: scans from the AH Ledger addon,
# and Auctionator's (or Auctioneer's) price file if you have one.
#
# "AH Ledger.cmd" starts it while you play: it sends the prices every time WoW saves them (logout,
#     exit or /reload) and closes by itself after WoW closes.
# "Upload scans.cmd" (-Scans) does it once: copies new addon scans to Documents\AH Ledger\Scans,
#     sends every scan the server doesn't have yet, and stops.
# It also installs the AH Ledger addon (the AHLedger folder next to this file) into WoW.
# To run the first-time setup again, delete config.json next to this file.
param([switch]$Scans)

$Port       = 8077
# The SavedVariables files that hold prices. Auctionator first: that is the one you use.
$PriceFiles = @("Auctionator.lua", "Auctioneer_Stats_OverTime.lua")
$AddonName  = "AHLedger"                          # the addon, and its SavedVariables file AHLedger.lua
$AddonFiles = Join-Path $PSScriptRoot $AddonName
$DocsFolder = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "AH Ledger"
$ScanFolder = Join-Path $DocsFolder "Scans"       # every scan as a CSV file
$SentList   = Join-Path $DocsFolder "sent-scans.txt"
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

# Returns the game folder, e.g. ...\World of Warcraft\_forever_: preferably one with a price file.
function Find-WowFolder {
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
    foreach ($game in "_forever_", "_*_") {
        foreach ($root in $roots) {
            if (-not (Test-Path -LiteralPath $root)) { continue }
            foreach ($name in @("$AddonName.lua") + $PriceFiles) {
                $hit = Get-ChildItem -Path (Join-Path $root "$game\WTF\Account\*\SavedVariables\$name") -File -ErrorAction SilentlyContinue |
                       Select-Object -First 1
                if ($hit) { return $hit.Directory.Parent.Parent.Parent.Parent.FullName }
            }
        }
    }
    # No prices saved yet: WoW Forever's folder will do, so the addon can be installed.
    foreach ($root in $roots) {
        $game = Join-Path $root "_forever_"
        if (Test-Path -LiteralPath (Join-Path $game "Interface")) { return $game }
    }
    return $null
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
        Write-Host "Couldn't find your WoW Forever folder." -ForegroundColor Yellow
        Write-Host "Paste it here, e.g. C:\Program Files (x86)\World of Warcraft\_forever_"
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

function Send-File($file, $label) {
    $headers = @{}
    if ($cfg.Token) { $headers["X-Token"] = $cfg.Token }
    # e.g. "1234567#1/Auctionator.lua": which WoW account folder the file came from
    if (-not $label) { $label = "$($file.Directory.Parent.Name)/$($file.Name)" }
    $name = [uri]::EscapeDataString($label)
    $mb = [math]::Round($file.Length / 1MB, 1)
    # When WoW saved the file: the server's Data check page shows it.
    $modified = ([DateTimeOffset]$file.LastWriteTimeUtc).ToUnixTimeSeconds()
    Say "Sending $($file.Name) ($mb MB, saved $($file.LastWriteTime.ToString('ddd d MMM HH:mm')))..."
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
            return (Send-File $file $label)
        }
        Say "Could not send: $($err.Exception.Message)" "Red"
        if ($detail) { Say "Server says: $detail" "Red" }
        if (-not (Test-Server $cfg.Server)) {
            $found = Find-Server   # the server may have a new address
            if ($found -and $found -ne $cfg.Server) {
                Say "Server moved to $found" "Yellow"
                $cfg.Server = $found
                Save-Config $cfg
                return (Send-File $file $label)
            }
        }
        return $false
    }
}

# ---------- The AH Ledger addon ----------

# Copies the addon into WoW's AddOns folder, or updates it when this program has a newer one.
function Install-Addon {
    if (-not (Test-Path -LiteralPath $AddonFiles)) { return }
    $target = Join-Path $cfg.WowPath "Interface\AddOns\$AddonName"
    $changed = $false
    foreach ($f in @(Get-ChildItem -LiteralPath $AddonFiles -File)) {
        $dest = Join-Path $target $f.Name
        if (-not (Test-Path -LiteralPath $dest) -or
            (Get-FileHash -LiteralPath $dest).Hash -ne (Get-FileHash -LiteralPath $f.FullName).Hash) { $changed = $true }
    }
    if (-not $changed) { return }
    $isNew = -not (Test-Path -LiteralPath $target)
    try {
        New-Item -ItemType Directory -Force -Path $target -ErrorAction Stop | Out-Null
        Copy-Item -Path (Join-Path $AddonFiles "*") -Destination $target -Force -ErrorAction Stop
        Say "Installed the AH Ledger addon in $target" "Green"
        if ($isNew) { Say "Restart WoW to load it, then open the auction house." "Yellow" }
        else { Say "Type /reload in WoW to load the new version." "Yellow" }
    } catch {
        Say "Could not install the AH Ledger addon: $($_.Exception.Message)" "Red"
        Say "Copy the AHLedger folder next to this program into $(Join-Path $cfg.WowPath 'Interface\AddOns') yourself." "Yellow"
    }
}

function Get-ScanSources {
    @(Get-ChildItem -Path (Join-Path $cfg.WowPath "WTF\Account\*\SavedVariables\$AddonName.lua") -File -ErrorAction SilentlyContinue)
}

# A Lua string as WoW saves it: \" \\ \n and \123 are escapes.
function Read-LuaString($s) {
    if ($s.IndexOf('\') -lt 0) { return $s }
    $out = New-Object System.Text.StringBuilder
    for ($i = 0; $i -lt $s.Length; $i++) {
        $c = $s[$i]
        if ($c -ne [char]'\' -or $i + 1 -ge $s.Length) { [void]$out.Append($c); continue }
        $i++
        $n = $s[$i]
        if ($n -ceq [char]'n') { [void]$out.Append([char]10) }
        elseif ($n -ceq [char]'t') { [void]$out.Append([char]9) }
        elseif ([char]::IsDigit($n)) {
            $digits = [string]$n
            while ($digits.Length -lt 3 -and $i + 1 -lt $s.Length -and [char]::IsDigit($s[$i + 1])) { $i++; $digits += $s[$i] }
            [void]$out.Append([char][int]$digits)
        }
        else { [void]$out.Append($n) }
    }
    return $out.ToString()
}

# Writes one scan as a CSV file in Documents\AH Ledger\Scans, unless it's there already.
function Save-Scan($lines) {
    if ($null -eq $lines -or $lines.Count -lt 2) { return $false }
    $meta = @{}
    foreach ($part in ($lines[0] -split ';')) {
        $kv = $part -split '=', 2
        if ($kv.Count -eq 2) { $meta[$kv[0]] = $kv[1] }
    }
    $fileName = "$($meta['id']) $($meta['realm']) $($meta['faction']).csv"
    foreach ($c in [IO.Path]::GetInvalidFileNameChars()) { $fileName = $fileName.Replace([string]$c, "_") }
    $path = Join-Path $ScanFolder $fileName
    if (Test-Path -LiteralPath $path) { return $false }
    [IO.File]::WriteAllLines($path, [string[]]$lines, (New-Object System.Text.UTF8Encoding $false))
    return $true
}

# The addon keeps its scans in WoW's saved variables (AHLedger.lua), one quoted line each:
#     "2318,95,240,12,1,\"Light Leather\"", -- [3]
# A scan starts with a "#AHLedger scan" line and ends at the closing brace.
function Export-Scans {
    New-Item -ItemType Directory -Force -Path $ScanFolder | Out-Null
    $new = 0
    foreach ($sv in (Get-ScanSources)) {
        $scan = $null
        foreach ($line in [IO.File]::ReadAllLines($sv.FullName, [Text.Encoding]::UTF8)) {
            if ($line -match '^\s*"((?:[^"\\]|\\.)*)"') {
                $text = Read-LuaString $matches[1]
                if ($text.StartsWith("#AHLedger scan")) {
                    if (Save-Scan $scan) { $new++ }
                    $scan = New-Object System.Collections.Generic.List[string]
                }
                if ($null -ne $scan) { $scan.Add($text) }
            } elseif ($line -match '^\s*\}') {
                if (Save-Scan $scan) { $new++ }
                $scan = $null
            }
        }
        if (Save-Scan $scan) { $new++ }
    }
    if ($new -gt 0) { Say "$new new scan(s) saved in $ScanFolder" "Green" }
    return $new
}

# Sends every scan in the Scans folder that hasn't been sent yet. Returns how many, or -1 on failure.
function Send-Scans {
    if (-not (Test-Path -LiteralPath $ScanFolder)) { return 0 }
    $done = @{}
    if (Test-Path -LiteralPath $SentList) {
        foreach ($n in (Get-Content -LiteralPath $SentList)) { $done[$n] = $true }
    }
    $count = 0
    foreach ($f in @(Get-ChildItem -LiteralPath $ScanFolder -Filter "*.csv" -File | Sort-Object Name)) {
        if ($done.ContainsKey($f.Name)) { continue }
        if (-not (Send-File $f "scans/$($f.Name)")) { return -1 }
        Add-Content -LiteralPath $SentList -Value $f.Name
        $count++
    }
    return $count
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
    # Scans from the AH Ledger addon: copy new ones to Documents, then send what's not sent yet.
    $stamp = ((Get-ScanSources) | ForEach-Object { $_.LastWriteTimeUtc.Ticks } | Measure-Object -Sum).Sum
    if ($stamp -and $sent["scans"] -ne $stamp) {
        Start-Sleep -Seconds 3   # let WoW finish writing
        [void](Export-Scans)
        $sent["scans"] = $stamp
    }
    if ((Send-Scans) -lt 0) {
        $script:retryAt = (Get-Date).AddSeconds(60)
        Say "Trying again in a minute."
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
Say "Scans:  $ScanFolder"
Install-Addon

if ($Scans) {
    # "Upload scans.cmd": once, then stop.
    [void](Export-Scans)
    $n = Send-Scans
    Write-Host ""
    if ($n -lt 0) { Say "Not everything was sent. Run Upload scans again when the server is reachable." "Red" }
    elseif ($n -eq 0) { Say "No new scans to send. In WoW: open the auction house, press Scan, then Save (or /reload)." "Yellow" }
    else { Say "$n scan(s) sent to the server." "Green" }
    Write-Host ""
    Read-Host "Press Enter to close" | Out-Null
    exit
}

$files = @(Find-PriceFiles $cfg.WowPath) + @(Get-ScanSources)
foreach ($f in $files) {
    Say "Watching $($f.Directory.Parent.Name)\$($f.Name), last saved by WoW $($f.LastWriteTime.ToString('ddd d MMM HH:mm'))"
}
if ($files.Count -eq 0) {
    Say "No prices saved yet. In WoW: open the auction house, press Scan in the AH Ledger panel, then Save." "Yellow"
}

Send-Changed   # anything WoW saved since last time

if ((Get-Wow).Count -eq 0) {
    Say "Waiting for World of Warcraft to start..."
    $warned = $false
    while ((Get-Wow).Count -eq 0) {
        $other = if ($warned) { $null } else { Find-OtherWow }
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
