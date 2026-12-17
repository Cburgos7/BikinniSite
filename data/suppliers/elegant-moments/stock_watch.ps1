# Uploads a freshly downloaded Elegant Moments stock file to the order agent.
#
# Run by the Windows scheduled task "VelvetTide Stock Watch" every 10 minutes.
# The supplier's B2B site sits behind Cloudflare bot protection, so the file is
# still downloaded by hand (b2b.elegantmoments.com > My account > Downloads).
# This script does the rest: when a newer *inventory*.csv appears in Downloads,
# it checks it looks like the feed, copies it to source/liveinventory.csv and
# uploads it to S3 with its download time as source-mtime (the agent's
# freshness clock). Log: out/stock_watch.log.
param(   # overrides exist for testing only
    [string]$Downloads = (Join-Path $env:USERPROFILE "Downloads"),
    [string]$Out       = "",
    [string]$Dest      = "",
    [string]$S3Uri     = "s3://velvettide-order-agent-585008062549/inventory/liveinventory.csv"
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Out)  { $Out  = Join-Path $here "out" }
if (-not $Dest) { $Dest = Join-Path $here "source\liveinventory.csv" }
$downloads = $Downloads; $dest = $Dest; $s3uri = $S3Uri
$state = Join-Path $Out "stock_watch.state"
$log   = Join-Path $Out "stock_watch.log"
$aws      = "C:\Program Files\Amazon\AWSCLIV2\aws.exe"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
function Write-Log($m) { "$(Get-Date -Format s)  $m" | Out-File -Append -Encoding utf8 $log }

$f = Get-ChildItem -Path $downloads -Filter "*inventory*.csv" -File -ErrorAction SilentlyContinue |
     Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $f) { exit 0 }
$key = "$($f.FullName)|$($f.Length)|$($f.LastWriteTimeUtc.Ticks)"
if ((Test-Path $state) -and ((Get-Content $state -Raw).Trim() -eq $key)) { exit 0 }

try {
    $header = Get-Content $f.FullName -TotalCount 1
    $rows   = (Get-Content $f.FullName | Measure-Object -Line).Lines
    if ($header -notmatch '"?SKU"?' -or $header -notmatch 'QTY_AVAILABLE' -or $rows -lt 500) {
        Write-Log "skipped $($f.Name): does not look like the stock feed ($rows lines)"
        $key | Set-Content -Encoding utf8 $state
        exit 0
    }
    if ((Test-Path $dest) -and (Get-Item $dest).LastWriteTimeUtc -ge $f.LastWriteTimeUtc) {
        $key | Set-Content -Encoding utf8 $state
        exit 0   # not newer than what the agent already has
    }
    $epoch = [int64]([DateTimeOffset]$f.LastWriteTimeUtc).ToUnixTimeSeconds()
    & $aws s3 cp $f.FullName $s3uri --region us-east-2 --only-show-errors --metadata "source-mtime=$epoch"
    if ($LASTEXITCODE -ne 0) { throw "aws s3 cp exited $LASTEXITCODE" }
    Copy-Item -Force $f.FullName $dest      # Copy-Item keeps the file's date
    $key | Set-Content -Encoding utf8 $state
    Write-Log "uploaded $($f.Name) ($rows lines, downloaded $($f.LastWriteTime))"
} catch {
    Write-Log "FAILED on $($f.Name): $_   (will retry in 10 min)"
    exit 1
}
