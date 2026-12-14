# Started by the Windows scheduled task "VelvetTide Order Agent" every 15 minutes.
# Sends only if flow/order_config.json has "agent": {"send_enabled": true};
# otherwise it is a dry run. Output goes to out/agent/scheduler.log.
$ErrorActionPreference = "Continue"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$log  = Join-Path $here "out\agent\scheduler.log"
New-Item -ItemType Directory -Force (Split-Path $log) | Out-Null
if ((Test-Path $log) -and (Get-Item $log).Length -gt 2MB) {
    Move-Item -Force $log "$log.old"
}
$env:PYTHONIOENCODING = "utf-8"
Set-Location $here
"===== $(Get-Date -Format s)" | Out-File -Append -Encoding utf8 $log
& "C:\Python310\python.exe" order_agent.py --scheduled *>&1 | Out-File -Append -Encoding utf8 $log
"exit code $LASTEXITCODE" | Out-File -Append -Encoding utf8 $log
