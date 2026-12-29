$ErrorActionPreference = "Continue"
$repo = "c:\Users\yash\yt\Short"
$python = "c:\Users\yash\yt\.venv\Scripts\python.exe"
$logDir = Join-Path $repo "work\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "ranking_queue.log"

Set-Location $repo
"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting Bigg Boss Ranking Auto-Upload..." | Tee-Object -FilePath $log -Append

# Wait up to 3 minutes for internet/DNS after laptop wake from sleep
$online = $false
for ($i = 0; $i -lt 18; $i++) {
    try {
        [System.Net.Dns]::GetHostEntry("www.youtube.com") | Out-Null
        $online = $true
        break
    } catch {
        Start-Sleep -Seconds 10
    }
}
if (-not $online) {
    "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Offline after 3 min wait — skipping run cleanly." | Tee-Object -FilePath $log -Append
    exit 0
}

& $python -m pipelines.bigg_boss_ranking.run --auto-upload --max-per-day 3 *>> $log
$code = $LASTEXITCODE
"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Finished with exit code $code" | Tee-Object -FilePath $log -Append
exit $code
