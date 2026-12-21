# 离线回归 + 前端生产构建校验
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$env:PYTHONPATH = "src"
& .venv\Scripts\python.exe -m pytest -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Push-Location web
npm run build
$code = $LASTEXITCODE
Pop-Location
exit $code
