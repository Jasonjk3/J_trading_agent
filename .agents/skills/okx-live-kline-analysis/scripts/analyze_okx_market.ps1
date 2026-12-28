param(
    [Parameter(Mandatory = $true)]
    [string]$InFile,

    [Parameter(Mandatory = $false)]
    [string]$OutReport = "",

    [Parameter(Mandatory = $false)]
    [int]$VpvrBuckets = 24
)

$ErrorActionPreference = "Stop"
$raw = [System.IO.File]::ReadAllText($InFile, [System.Text.UTF8Encoding]::new($false))
$d = $raw | ConvertFrom-Json

$sb = New-Object System.Text.StringBuilder
function WL([string]$s) { [void]$sb.AppendLine($s) }

function First-Item($x) {
    if ($null -eq $x) { return $null }
    if ($x -is [System.Array]) {
        if ($x.Count -eq 0) { return $null }
        return $x[0]
    }
    return $x
}

function Parse-Candles($arr) {
    $list = New-Object System.Collections.Generic.List[object]
    if ($null -eq $arr) { return $list }
    for ($i = $arr.Count - 1; $i -ge 0; $i--) {
        $r = $arr[$i]
        $ts = [int64]$r[0]
        $dt = [DateTimeOffset]::FromUnixTimeMilliseconds($ts).ToOffset([TimeSpan]::FromHours(8)).ToString("yyyy-MM-dd HH:mm")
        $list.Add([pscustomobject]@{
            ts    = $ts
            dt    = $dt
            o     = [double]$r[1]
            h     = [double]$r[2]
            l     = [double]$r[3]
            c     = [double]$r[4]
            vol   = [double]$r[6]
            quote = [double]$r[7]
        })
    }
    return $list
}

function Fmt-Px([double]$val, [int]$dec) {
    return $val.ToString("N$dec")
}

function Calc-EMA($candles, [int]$period, [int]$dec) {
    if ($candles.Count -lt $period) { return "N/A" }
    $k = 2.0 / ($period + 1.0)
    $sum = 0.0
    for ($i = 0; $i -lt $period; $i++) { $sum += $candles[$i].c }
    $ema = $sum / $period
    for ($i = $period; $i -lt $candles.Count; $i++) {
        $ema = ($candles[$i].c - $ema) * $k + $ema
    }
    return Fmt-Px $ema $dec
}

function Calc-BB($candles, [int]$period, [int]$dec) {
    if ($candles.Count -lt $period) { return "N/A" }
    $sum = 0.0
    for ($i = $candles.Count - $period; $i -lt $candles.Count; $i++) { $sum += $candles[$i].c }
    $mean = $sum / $period
    $sq = 0.0
    for ($i = $candles.Count - $period; $i -lt $candles.Count; $i++) {
        $diff = $candles[$i].c - $mean
        $sq += $diff * $diff
    }
    $sd = [math]::Sqrt($sq / $period)
    return ("U={0} M={1} L={2}" -f (Fmt-Px ($mean + 2*$sd) $dec), (Fmt-Px $mean $dec), (Fmt-Px ($mean - 2*$sd) $dec))
}

function Calc-RSI($candles, [int]$period = 14) {
    if ($candles.Count -le $period) { return "N/A" }
    $avgGain = 0.0; $avgLoss = 0.0
    for ($i = 1; $i -le $period; $i++) {
        $chg = $candles[$i].c - $candles[$i-1].c
        if ($chg -gt 0) { $avgGain += $chg } else { $avgLoss -= $chg }
    }
    $avgGain /= $period; $avgLoss /= $period
    for ($i = $period + 1; $i -lt $candles.Count; $i++) {
        $chg = $candles[$i].c - $candles[$i-1].c
        $g = if ($chg -gt 0) { $chg } else { 0.0 }
        $l = if ($chg -lt 0) { -$chg } else { 0.0 }
        $avgGain = ($avgGain * ($period - 1) + $g) / $period
        $avgLoss = ($avgLoss * ($period - 1) + $l) / $period
    }
    if ($avgLoss -eq 0) { return "100.00" }
    $rs = $avgGain / $avgLoss
    return ([math]::Round(100.0 - (100.0 / (1.0 + $rs)), 2)).ToString("F2")
}

function Calc-ATR($candles, [int]$period, [int]$dec) {
    if ($candles.Count -le $period) { return "N/A" }
    $trs = New-Object System.Collections.Generic.List[double]
    for ($i = 1; $i -lt $candles.Count; $i++) {
        $h = $candles[$i].h; $l = $candles[$i].l; $pc = $candles[$i-1].c
        $tr = [math]::Max($h - $l, [math]::Max([math]::Abs($h - $pc), [math]::Abs($l - $pc)))
        $trs.Add($tr)
    }
    $atr = 0.0
    for ($i = 0; $i -lt $period; $i++) { $atr += $trs[$i] }
    $atr /= $period
    for ($i = $period; $i -lt $trs.Count; $i++) {
        $atr = ($atr * ($period - 1) + $trs[$i]) / $period
    }
    return Fmt-Px $atr $dec
}

# Backward-compatible field lookup (supports both new generic keys and legacy ETH keys)
$tSwap  = First-Item ($(if ($null -ne $d.swapTicker) { $d.swapTicker } else { $d.ethSwapTicker }))
$tSpot  = First-Item ($(if ($null -ne $d.spotTicker) { $d.spotTicker } else { $d.ethSpotTicker }))
$tBench = First-Item ($(if ($null -ne $d.benchmarkTicker) { $d.benchmarkTicker } else { $d.btcSwapTicker }))
$fr     = First-Item $d.fundingRate
$oi     = First-Item $d.openInterest
$bk     = First-Item $d.books

$swapId = if ($null -ne $d.swapInstId) { $d.swapInstId } else { $tSwap.instId }
$lastPx = [double]$tSwap.last
$dec = if ($lastPx -ge 100) { 2 } elseif ($lastPx -ge 1) { 4 } else { 6 }

WL "=== LIVE OKX MARKET & DERIVATIVES SNAPSHOT ==="
WL ("InstId: {0} | FetchedAt(UTC): {1}" -f $swapId, $d.fetchedAtUtc)
WL ("Swap: last={0} open24h={1} high24h={2} low24h={3} vol24h(Coin)={4:N0}" -f (Fmt-Px $lastPx $dec), (Fmt-Px ([double]$tSwap.open24h) $dec), (Fmt-Px ([double]$tSwap.high24h) $dec), (Fmt-Px ([double]$tSwap.low24h) $dec), [double]$tSwap.volCcy24h)
if ($null -ne $tSpot) {
    $spotPx = [double]$tSpot.last
    WL ("Spot: last={0} | Swap-Spot Basis={1} ({2:P3})" -f (Fmt-Px $spotPx $dec), (Fmt-Px ($lastPx - $spotPx) $dec), (($lastPx - $spotPx) / [math]::Max($spotPx, 1e-9)))
}
if ($null -ne $tBench -and $tBench.instId -ne $swapId) {
    $benchPx = [double]$tBench.last
    WL ("Benchmark ({0}): last={1:N2} | Ratio={2:N5}" -f $tBench.instId, $benchPx, ($lastPx / [math]::Max($benchPx, 1e-9)))
}
if ($null -ne $fr) {
    WL ("Funding: current={0:P4} next={1:P4}" -f [double]$fr.fundingRate, [double]$fr.nextFundingRate)
}
if ($null -ne $oi) {
    WL ("OKX OpenInterest: {0:N0} Coin (~{1:N0} USDT)" -f [double]$oi.oiCcy, ([double]$oi.oiCcy * $lastPx))
}
if ($null -ne $bk -and $null -ne $bk.bids -and $null -ne $bk.asks) {
    $bidSum = 0.0; $askSum = 0.0
    $bk.bids | Select-Object -First 20 | ForEach-Object { $bidSum += [double]$_[1] }
    $bk.asks | Select-Object -First 20 | ForEach-Object { $askSum += [double]$_[1] }
    WL ("Orderbook Top20 Depth: Bids={0:N0} vs Asks={1:N0} (Bid/Ask Ratio={2:N2})" -f $bidSum, $askSum, ($bidSum / [math]::Max($askSum, 1e-9)))
}

$c1W  = Parse-Candles $d.candles_1W
$c1D  = Parse-Candles $d.candles_1D
$c4H  = Parse-Candles $d.candles_4H
$c1H  = Parse-Candles $d.candles_1H
$c15m = Parse-Candles $d.candles_15m

WL ""
WL "=== MULTI-TIMEFRAME INDICATORS ==="
foreach ($pair in @(@("1W",$c1W), @("1D",$c1D), @("4H",$c4H), @("1H",$c1H), @("15m",$c15m))) {
    $tf = $pair[0]; $cs = $pair[1]
    WL ("[{0,-3}] n={1,3} | EMA7={2} EMA20={3} EMA50={4} EMA100={5} EMA200={6} | BB20({7}) | RSI14={8} | ATR14={9}" -f `
        $tf, $cs.Count, (Calc-EMA $cs 7 $dec), (Calc-EMA $cs 20 $dec), (Calc-EMA $cs 50 $dec), (Calc-EMA $cs 100 $dec), (Calc-EMA $cs 200 $dec), (Calc-BB $cs 20 $dec), (Calc-RSI $cs 14), (Calc-ATR $cs 14 $dec))
}

WL ""
WL "=== 100-WEEK EXTREMES (TOP 5 HIGHS / BOTTOM 5 LOWS) ==="
WL "Weekly Highs:"
$c1W | Sort-Object h -Descending | Select-Object -First 5 | ForEach-Object {
    WL ("  {0} | H:{1} C:{2}" -f $_.dt.Substring(0,10), (Fmt-Px $_.h $dec), (Fmt-Px $_.c $dec))
}
WL "Weekly Lows:"
$c1W | Sort-Object l | Select-Object -First 5 | ForEach-Object {
    WL ("  {0} | L:{1} C:{2}" -f $_.dt.Substring(0,10), (Fmt-Px $_.l $dec), (Fmt-Px $_.c $dec))
}

WL ""
WL "=== WEEKLY (1W) LAST 12 CANDLES ==="
$c1W | Select-Object -Last 12 | ForEach-Object {
    WL ("{0} | O:{1} H:{2} L:{3} C:{4} | Vol:{5:N0}" -f $_.dt.Substring(0,10), (Fmt-Px $_.o $dec), (Fmt-Px $_.h $dec), (Fmt-Px $_.l $dec), (Fmt-Px $_.c $dec), $_.vol)
}

WL ""
WL "=== DAILY (1D) LAST 30 CANDLES ==="
$c1D | Select-Object -Last 30 | ForEach-Object {
    WL ("{0} | O:{1} H:{2} L:{3} C:{4} | Vol:{5:N0}" -f $_.dt.Substring(0,10), (Fmt-Px $_.o $dec), (Fmt-Px $_.h $dec), (Fmt-Px $_.l $dec), (Fmt-Px $_.c $dec), $_.vol)
}

WL ""
WL "=== 4H SWING PIVOTS (LAST 240 BARS = 40 DAYS, 3-BAR FRACTAL) ==="
for ($i = 3; $i -lt $c4H.Count - 3; $i++) {
    $b = $c4H[$i]
    $isHigh = ($b.h -ge $c4H[$i-1].h) -and ($b.h -ge $c4H[$i-2].h) -and ($b.h -ge $c4H[$i-3].h) -and ($b.h -gt $c4H[$i+1].h) -and ($b.h -gt $c4H[$i+2].h) -and ($b.h -gt $c4H[$i+3].h)
    $isLow  = ($b.l -le $c4H[$i-1].l) -and ($b.l -le $c4H[$i-2].l) -and ($b.l -le $c4H[$i-3].l) -and ($b.l -lt $c4H[$i+1].l) -and ($b.l -lt $c4H[$i+2].l) -and ($b.l -lt $c4H[$i+3].l)
    if ($isHigh) { WL ("  [4H HIGH] {0} -> {1} (C:{2})" -f $b.dt, (Fmt-Px $b.h $dec), (Fmt-Px $b.c $dec)) }
    if ($isLow)  { WL ("  [4H LOW ] {0} -> {1} (C:{2})" -f $b.dt, (Fmt-Px $b.l $dec), (Fmt-Px $b.c $dec)) }
}

WL ""
WL "=== 40-DAY 4H VOLUME PROFILE (VPVR, DYNAMIC BUCKETS) ==="
$min4H = ($c4H | Measure-Object -Property l -Minimum).Minimum
$max4H = ($c4H | Measure-Object -Property h -Maximum).Maximum
$span = [math]::Max($max4H - $min4H, 1e-6)
$rawStep = $span / [math]::Max($VpvrBuckets, 10)
$mag = [math]::Pow(10, [math]::Floor([math]::Log10($rawStep)))
$norm = $rawStep / $mag
$nice = if ($norm -le 1.5) { 1.0 } elseif ($norm -le 3.5) { 2.5 } elseif ($norm -le 7.5) { 5.0 } else { 10.0 }
$step = $nice * $mag

$buckets = @{}
foreach ($b in $c4H) {
    $typ = ($b.h + $b.l + $b.c) / 3.0
    $bkKey = [math]::Floor($typ / $step) * $step
    $kStr = $bkKey.ToString("F$dec")
    if (-not $buckets.ContainsKey($kStr)) {
        $buckets[$kStr] = [pscustomobject]@{ lo = $bkKey; hi = ($bkKey + $step); vol = 0.0 }
    }
    $buckets[$kStr].vol += $b.vol
}
$sortedBuckets = $buckets.Values | Sort-Object lo -Descending
$maxVol = ($sortedBuckets | Measure-Object -Property vol -Maximum).Maximum
$avgVol = ($sortedBuckets | Measure-Object -Property vol -Average).Average
foreach ($item in $sortedBuckets) {
    $barLen = [int]([math]::Round(($item.vol / [math]::Max($maxVol, 1e-9)) * 28))
    $tag = if ($item.vol -ge $maxVol * 0.90) { " <-- POC" } elseif ($item.vol -ge $avgVol * 1.45) { " [HVN]" } elseif ($item.vol -le $avgVol * 0.55) { " [LVN]" } else { "" }
    WL ("  {0} - {1} | {2,12:N0} | {3}{4}" -f (Fmt-Px $item.lo $dec), (Fmt-Px $item.hi $dec), $item.vol, ("#" * $barLen), $tag)
}

WL ""
WL "=== RECENT 1H CANDLES (LAST 20) ==="
$c1H | Select-Object -Last 20 | ForEach-Object {
    WL ("{0} | O:{1} H:{2} L:{3} C:{4} | Vol:{5:N0}" -f $_.dt, (Fmt-Px $_.o $dec), (Fmt-Px $_.h $dec), (Fmt-Px $_.l $dec), (Fmt-Px $_.c $dec), $_.vol)
}

if ($null -ne $d.fundingHistory -and $d.fundingHistory.Count -gt 0) {
    WL ""
    WL "=== RECENT FUNDING RATE HISTORY (LAST 10) ==="
    $d.fundingHistory | Select-Object -First 10 | ForEach-Object {
        $fdt = [DateTimeOffset]::FromUnixTimeMilliseconds([int64]$_.fundingTime).ToOffset([TimeSpan]::FromHours(8)).ToString("MM-dd HH:mm")
        WL ("  {0} -> {1:P4}" -f $fdt, [double]$_.fundingRate)
    }
}

$text = $sb.ToString()
if (-not [string]::IsNullOrWhiteSpace($OutReport)) {
    $rDir = Split-Path -Parent $OutReport
    if (-not [string]::IsNullOrWhiteSpace($rDir) -and -not (Test-Path $rDir)) {
        New-Item -ItemType Directory -Path $rDir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($OutReport, $text, [System.Text.UTF8Encoding]::new($false))
    Write-Output ("OK: analyzed {0} -> {1} ({2} lines)" -f $swapId, $OutReport, $text.Split("`n").Count)
} else {
    Write-Output $text
}
