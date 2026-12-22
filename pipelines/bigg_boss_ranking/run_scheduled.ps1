$ErrorActionPreference = "Continue"
$repo = "c:\Users\yash\yt\Short"
$python = "c:\Users\yash\yt\.venv\Scripts\python.exe"
$logDir = Join-Path $repo "work\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$log = Join-Path $logDir "ranking_queue.log"

Set-Location $repo
"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Starting Bigg Boss Ranking Queue..." | Tee-Object -FilePath $log -Append
& $python -m pipelines.bigg_boss_ranking.run --push-telegram *>> $log
$code = $LASTEXITCODE
"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] Finished with exit code $code" | Tee-Object -FilePath $log -Append
exit $code
