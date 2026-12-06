@echo off
REM CryptoScope AI launcher for Windows.   start.bat        -> production (http://localhost:8000)
REM                                        start.bat dev    -> development (UI on :5173)
setlocal
cd /d "%~dp0"
where python >nul 2>nul || (echo ERROR: Python 3.11+ is required: https://www.python.org/downloads/ & exit /b 1)
where node >nul 2>nul || (echo ERROR: Node.js 18+ is required: https://nodejs.org/ & exit /b 1)
if not exist .env copy .env.example .env >nul
if not exist backend\.venv python -m venv backend\.venv
backend\.venv\Scripts\pip install -q --disable-pip-version-check -r backend\requirements.txt
if not exist frontend\node_modules (pushd frontend & call npm install --no-audit --no-fund & popd)
if /i "%1"=="dev" (
  start "CryptoScope UI" /d frontend cmd /c npm run dev
  start "" http://localhost:5173
  pushd backend & ..\backend\.venv\Scripts\uvicorn app.main:app --port 8000 --reload & popd
  exit /b
)
if not exist frontend\dist\index.html (pushd frontend & call npm run build & popd)
start "" http://localhost:8000
pushd backend & .venv\Scripts\uvicorn app.main:app --port 8000 & popd
