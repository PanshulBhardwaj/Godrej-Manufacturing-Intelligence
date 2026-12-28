# Godrej Manufacturing Intelligence - one-click start (Windows PowerShell 5.1 or newer)
# Usage:   .\start.ps1            start everything and open the browser
#          .\start.ps1 -Check     only check the setup, start nothing
# If Windows blocks the script:  powershell -ExecutionPolicy Bypass -File .\start.ps1
param([switch]$Check, [int]$ApiPort = 8000, [int]$WebPort = 5173)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$api = Join-Path $root 'backend'
$web = Join-Path $root 'frontend'
$isWin = ($env:OS -eq 'Windows_NT')

function Ok($t)   { Write-Host "  [OK]   $t" -ForegroundColor Green }
function Info($t) { Write-Host "  [..]   $t" -ForegroundColor Cyan }
function Fail($t) { Write-Host "  [FAIL] $t" -ForegroundColor Red; exit 1 }
function Healthy  { try { (Invoke-RestMethod "http://127.0.0.1:$ApiPort/api/health" -TimeoutSec 2).status -eq 'ok' } catch { $false } }
function WebUp    { try { (Invoke-WebRequest "http://localhost:$WebPort/" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { $false } }
function PortBusy($p) { $c = New-Object Net.Sockets.TcpClient; try { $c.Connect('127.0.0.1', $p); $true } catch { $false } finally { $c.Close() } }

Write-Host "`nGodrej Manufacturing Intelligence" -ForegroundColor White

# 1. Tools
if ($isWin) { $venvPy = Join-Path $api '.venv\Scripts\python.exe' } else { $venvPy = Join-Path $api '.venv/bin/python' }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { Fail 'Node.js is not installed. Get it from https://nodejs.org (version 20 or newer).' }
Ok "Node $(node --version)"
if (-not (Test-Path $venvPy)) {
    $py = @('python', 'py', 'python3') | Where-Object { Get-Command $_ -ErrorAction SilentlyContinue } | Select-Object -First 1
    if (-not $py) { Fail 'Python is not installed. Get it from https://www.python.org (version 3.11 or newer, 64-bit).' }
    if ($Check) { Fail 'The Python environment has not been created yet. Run .\start.ps1 without -Check.' }
    Info 'Creating the Python environment (first run only)'
    & $py -m venv (Join-Path $api '.venv')
    if ($LASTEXITCODE -ne 0) { Fail 'Could not create the Python environment.' }
}
Ok (& $venvPy --version)

# 2. Configuration
$envFile = Join-Path $api '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $api '.env.example') $envFile; Ok 'Created backend\.env from the example' } else { Ok 'backend\.env found' }

# 3. Packages: installed only when the list has changed
function Sync($file, $stamp, [scriptblock]$install, $name) {
    $h = (Get-FileHash $file -Algorithm SHA256).Hash
    if ((Test-Path $stamp) -and ((Get-Content $stamp -Raw).Trim() -eq $h)) { Ok "$name packages are up to date"; return }
    if ($Check) { Info "$name packages will be installed on the next start"; return }
    Info "Installing $name packages (this can take a few minutes)"
    & $install
    if ($LASTEXITCODE -ne 0) { Fail "$name packages could not be installed. The message above says why." }
    Set-Content $stamp $h; Ok "$name packages installed"
}
$ErrorActionPreference = 'Continue'      # pip and npm write notices to the error stream
Sync (Join-Path $api 'requirements.txt') (Join-Path $api '.venv/.requirements.sha') { & $venvPy -m pip install --disable-pip-version-check -q -r (Join-Path $api 'requirements.txt') } 'Backend'
if (-not (Test-Path (Join-Path $web 'node_modules'))) { Remove-Item (Join-Path $web 'node_modules/.package.sha') -ErrorAction SilentlyContinue }
Sync (Join-Path $web 'package-lock.json') (Join-Path $web 'node_modules/.package.sha') { Push-Location $web; npm install --no-audit --no-fund --loglevel=error; Pop-Location } 'Frontend'
$ErrorActionPreference = 'Stop'

# 4. The app and its database load without errors
Push-Location $api
$ErrorActionPreference = 'Continue'
$out = & $venvPy -c "import app.main; from app.database import engine; engine.connect().close(); print('ready')" 2>&1
$code = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
Pop-Location
if ($code -ne 0) { $out | Select-Object -Last 12 | ForEach-Object { Write-Host "         $_" }; Fail 'The backend cannot start. The lines above say why.' }
Ok 'Backend and database connection'
if ($Check) { Write-Host "`nSetup looks good. Run .\start.ps1 to start.`n"; exit 0 }

# 5. Start. New tables and demo data are added automatically; existing records are never changed.
$shell = (Get-Process -Id $PID).Path
if (Healthy) { Ok "Backend is already running on port $ApiPort" }
elseif (PortBusy $ApiPort) { Fail "Port $ApiPort is used by another program. Close it, or run: .\start.ps1 -ApiPort 8001" }
else {
    Info 'Starting the backend'
    $cmd = "Set-Location '$api'; & '$venvPy' -m uvicorn app.main:app --reload --port $ApiPort"
    Start-Process $shell -ArgumentList '-NoExit', '-Command', "`"$cmd`"" | Out-Null
    $n = 0; while (-not (Healthy)) { Start-Sleep 1; $n++; if ($n -gt 90) { Fail 'The backend did not start in 90 seconds. Look at its window for the error.' } }
    Ok "Backend running on port $ApiPort"
}
if (WebUp) { Ok "Frontend is already running on port $WebPort" }
elseif (PortBusy $WebPort) { Fail "Port $WebPort is used by another program. Close it, or run: .\start.ps1 -WebPort 5174" }
else {
    Info 'Starting the frontend'
    $cmd = "Set-Location '$web'; `$env:VITE_API_TARGET='http://127.0.0.1:$ApiPort'; npm run dev -- --port $WebPort --strictPort"
    Start-Process $shell -ArgumentList '-NoExit', '-Command', "`"$cmd`"" | Out-Null
    $n = 0; while (-not (WebUp)) { Start-Sleep 1; $n++; if ($n -gt 60) { Fail 'The frontend did not start in 60 seconds. Look at its window for the error.' } }
    Ok "Frontend running on port $WebPort"
}
Write-Host "`nReady: http://localhost:$WebPort   (to stop, close the two windows that opened)`n" -ForegroundColor White
if ($isWin) { Start-Process "http://localhost:$WebPort" }
