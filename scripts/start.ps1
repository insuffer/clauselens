param(
  [int]$Port = 8000,
  [switch]$Rebuild
)

# 一键启动衡契 HENGQI AI：构建前端（如需）并由 FastAPI 同源托管。
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
  Write-Host "[setup] 创建 Python 虚拟环境 .venv ..." -ForegroundColor Cyan
  uv venv .venv --python 3.11
  uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
}

if ($Rebuild -or -not (Test-Path "web\dist\index.html")) {
  Write-Host "[build] 安装依赖并构建前端 ..." -ForegroundColor Cyan
  Push-Location web
  if (-not (Test-Path "node_modules")) { npm install --no-audit --no-fund }
  npm run build
  Pop-Location
}

$env:PYTHONPATH = "src"
Write-Host "[serve] http://127.0.0.1:$Port" -ForegroundColor Green
Write-Host "        演示账号：lin.zhiyuan@xinghe-tech.cn / hengqi2025（验证码 888888）"
& .venv\Scripts\python.exe -m clauselens serve --host 127.0.0.1 --port $Port
