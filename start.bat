@echo off
setlocal EnableExtensions
REM CryptoScope AI launcher for Windows.
REM   start.bat          production: builds the UI once, serves everything on http://localhost:8000
REM   start.bat dev      development: hot reload (UI on http://localhost:5173)
REM   start.bat check    diagnose what is missing (Python, Node, port, branch, files)
REM Another port:  set PORT_OVERRIDE=8001 ^& start.bat
REM The window stays open on errors so you can read them.
cd /d "%~dp0"

set "PORT=8000"
if defined PORT_OVERRIDE set "PORT=%PORT_OVERRIDE%"

REM ---- find a usable Python (the "py" launcher is more reliable than the Microsoft Store "python" stub)
set "PY="
where py >nul 2>nul && py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PY=python"

if /i "%1"=="check" goto :check

if not exist backend\app\main.py goto :wrongbranch
if not exist frontend\package.json goto :wrongbranch

if not defined PY goto :nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 goto :oldpython

where node >nul 2>nul
if errorlevel 1 goto :nonode

netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul
if not errorlevel 1 goto :portbusy

if not exist .env copy .env.example .env >nul

echo ==> Backend dependencies
if not exist backend\.venv\Scripts\python.exe (
  %PY% -m venv backend\.venv
  if errorlevel 1 goto :fail
)
backend\.venv\Scripts\python -m pip install -q --disable-pip-version-check -r backend\requirements.txt
if errorlevel 1 goto :fail

echo ==> Frontend dependencies
if not exist frontend\node_modules (
  call :npm_install
  if errorlevel 1 goto :fail
)

if /i "%1"=="dev" goto :dev

if not exist frontend\dist\index.html (
  echo ==> Building the UI
  call :npm_build
  if errorlevel 1 goto :fail
)
echo ==> CryptoScope AI running at http://localhost:%PORT%   (close this window or press Ctrl+C to stop)
start "" http://localhost:%PORT%
pushd backend
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port %PORT%
popd
echo Server stopped.
goto :end

:dev
echo ==> Development mode: UI http://localhost:5173   API http://127.0.0.1:%PORT%/docs
start "CryptoScope UI" /d frontend cmd /k npm run dev
start "" http://localhost:5173
pushd backend
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port %PORT% --reload
popd
echo Server stopped.
goto :end

:npm_install
pushd frontend
call npm install --no-audit --no-fund
set "RC=%errorlevel%"
popd
exit /b %RC%

:npm_build
pushd frontend
call npm run build
set "RC=%errorlevel%"
popd
exit /b %RC%

:check
echo == CryptoScope AI environment check ==
if defined PY (%PY% --version) else (echo python : MISSING)
where node >nul 2>nul && (node --version) || echo node : MISSING
where git >nul 2>nul && (git rev-parse --abbrev-ref HEAD) || echo branch : unknown
if exist backend\app\main.py (echo files : backend OK) else (echo files : backend MISSING - wrong branch)
if exist frontend\package.json (echo files : frontend OK) else (echo files : frontend MISSING - wrong branch)
netstat -ano | findstr /R /C:":%PORT% .*LISTENING" >nul && (echo port %PORT% : BUSY) || (echo port %PORT% : free)
goto :end

:wrongbranch
echo ERROR: project files not found. The code is on the branch claude/kind-dirac-p026fb (main only has a README).
echo Run:  git checkout claude/kind-dirac-p026fb
goto :fail
:nopython
echo ERROR: Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
goto :fail
:oldpython
echo ERROR: Python 3.11 or newer is required. You have:
%PY% --version
goto :fail
:nonode
echo ERROR: Node.js 18 or newer was not found. Install it from https://nodejs.org/
goto :fail
:portbusy
echo ERROR: port %PORT% is already in use. Close the other program, or run:  set PORT_OVERRIDE=8001 ^& start.bat
goto :fail

:fail
echo.
echo Startup stopped. Run "start.bat check" and send me the output together with the messages above.
:end
pause
endlocal
