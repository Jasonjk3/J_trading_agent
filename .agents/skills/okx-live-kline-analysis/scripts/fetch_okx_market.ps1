param(
    [Parameter(Mandatory = $false)]
    [string]$Symbol = "ETH",

    [Parameter(Mandatory = $false)]
    [string]$OutFile = "",

    [Parameter(Mandatory = $false)]
    [string]$BenchmarkSymbol = "BTC"
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13

# Normalize symbol inputs like "ETH", "eth-usdt", "ETH-USDT-SWAP" -> base "ETH"
$clean = $Symbol.Trim().ToUpper()
$clean = $clean -replace "-USDT-SWAP$", ""
$clean = $clean -replace "-USDT$", ""
$clean = $clean -replace "USDT$", ""

$swapId = "$clean-USDT-SWAP"
$spotId = "$clean-USDT"

$benchClean = $BenchmarkSymbol.Trim().ToUpper() -replace "-USDT-SWAP$", "" -replace "-USDT$", "" -replace "USDT$", ""
$benchSwapId = "$benchClean-USDT-SWAP"

if ([string]::IsNullOrWhiteSpace($OutFile)) {
    $OutFile = Join-Path $env:TEMP ("okx_{0}_live.json" -f $clean.ToLower())
}
$parentDir = Split-Path -Parent $OutFile
if (-not [string]::IsNullOrWhiteSpace($parentDir) -and -not (Test-Path $parentDir)) {
    New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
}

$script:workingHost = $null
$script:workingProxy = $null

function Get-ProxyCandidates {
    $list = New-Object System.Collections.Generic.List[object]
    $list.Add($null)
    foreach ($envName in @("OKX_PROXY", "HTTPS_PROXY", "HTTP_PROXY")) {
        $val = [Environment]::GetEnvironmentVariable($envName)
        if (-not [string]::IsNullOrWhiteSpace($val) -and -not $list.Contains($val.Trim())) {
            $list.Add($val.Trim())
        }
    }
    foreach ($p in @("http://127.0.0.1:7890", "http://127.0.0.1:7897", "http://127.0.0.1:10809", "http://127.0.0.1:10808")) {
        if (-not $list.Contains($p)) { $list.Add($p) }
    }
    return $list
}

function Invoke-OkxGet([string]$path, [bool]$optional = $false) {
    if ($null -ne $script:workingHost) {
        try {
            $uri = "$($script:workingHost)$path"
            if ($null -eq $script:workingProxy) {
                $resp = Invoke-RestMethod -Uri $uri -Method Get -TimeoutSec 10
            } else {
                $resp = Invoke-RestMethod -Uri $uri -Method Get -Proxy $script:workingProxy -TimeoutSec 10
            }
            if ($null -ne $resp -and $resp.code -eq "0") { return $resp.data }
        } catch {
            if ($optional) { return @() }
            throw
        }
    }

    $hosts = @("https://www.okx.com/api/v5", "https://aws.okx.com/api/v5")
    foreach ($p in (Get-ProxyCandidates)) {
        foreach ($h in $hosts) {
            try {
                $uri = "$h$path"
                if ($null -eq $p) {
                    $resp = Invoke-RestMethod -Uri $uri -Method Get -TimeoutSec 8
                } else {
                    $resp = Invoke-RestMethod -Uri $uri -Method Get -Proxy $p -TimeoutSec 8
                }
                if ($null -ne $resp -and $resp.code -eq "0") {
                    $script:workingHost = $h
                    $script:workingProxy = $p
                    return $resp.data
                }
            } catch {
                continue
            }
        }
    }
    if ($optional) { return @() }
    throw "Failed to reach OKX public API for path: $path"
}

$swapTicker = Invoke-OkxGet "/market/ticker?instId=$swapId"
$spotTicker = Invoke-OkxGet "/market/ticker?instId=$spotId" $true
$benchTicker = if ($clean -ne $benchClean) { Invoke-OkxGet "/market/ticker?instId=$benchSwapId" $true } else { $swapTicker }

$result = [ordered]@{
    symbol = $clean
    swapInstId = $swapId
    spotInstId = $spotId
    benchmarkInstId = $benchSwapId
    fetchedAtUtc = (Get-Date).ToUniversalTime().ToString("o")
    swapTicker = $swapTicker
    spotTicker = $spotTicker
    benchmarkTicker = $benchTicker
    fundingRate = Invoke-OkxGet "/public/funding-rate?instId=$swapId" $true
    fundingHistory = Invoke-OkxGet "/public/funding-rate-history?instId=$swapId&limit=16" $true
    openInterest = Invoke-OkxGet "/public/open-interest?instType=SWAP&instId=$swapId" $true
    books = Invoke-OkxGet "/market/books?instId=$swapId&sz=50" $true
    candles_1W = Invoke-OkxGet "/market/candles?instId=$swapId&bar=1W&limit=100"
    candles_1D = Invoke-OkxGet "/market/candles?instId=$swapId&bar=1D&limit=200"
    candles_4H = Invoke-OkxGet "/market/candles?instId=$swapId&bar=4H&limit=240"
    candles_1H = Invoke-OkxGet "/market/candles?instId=$swapId&bar=1H&limit=240"
    candles_15m = Invoke-OkxGet "/market/candles?instId=$swapId&bar=15m&limit=192"
}

$json = $result | ConvertTo-Json -Depth 10 -Compress
[System.IO.File]::WriteAllText($OutFile, $json, [System.Text.UTF8Encoding]::new($false))

$lastPx = if ($swapTicker -is [System.Array]) { $swapTicker[0].last } else { $swapTicker.last }
Write-Output ("OK: instId={0} last={1} host={2} proxy={3} saved={4}" -f $swapId, $lastPx, $script:workingHost, $script:workingProxy, $OutFile)
