# 开发模式：启动 FastAPI(8000) 与 Vite 热更新前端(5173)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

if (-not (Test-Path ".venv\Scripts\python.exe")) {
  Write-Host "[setup] 创建虚拟环境并安装依赖 ..." -ForegroundColor Cyan
  uv venv .venv --python 3.11
  uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
}
if (-not (Test-Path "web\node_modules")) {
  Push-Location web; npm install --no-audit --no-fund; Pop-Location
}

$env:PYTHONPATH = "src"
$backend = Start-Process -FilePath ".venv\Scripts\python.exe" `
  -ArgumentList "-m", "uvicorn", "clauselens.api:app", "--host", "127.0.0.1", "--port", "8000", "--reload" `
  -WorkingDirectory $Root -PassThru -WindowStyle Hidden
Write-Host "[api] http://127.0.0.1:8000  (pid $($backend.Id))" -ForegroundColor Green

Push-Location web
try {
  npm run dev
} finally {
  Pop-Location
  if ($backend -and -not $backend.HasExited) { Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue }
}
