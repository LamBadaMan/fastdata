<#
  fastdata - set up the server in the Windows VM. Run once; run again to repair.
  No administrator rights needed, and nothing starts automatically.

  From the project folder, in a normal PowerShell window:
      powershell -ExecutionPolicy Bypass -File scripts\install.ps1
  Option:
      -NoShortcut   do not put a "fastdata" shortcut on the desktop

  What it does:
    1. installs uv (for this user) if it is missing
    2. installs x64 Python 3.12 and the exact package versions from uv.lock into .venv
    3. checks that Python is x64 and that polars and blpapi load
    4. creates .env from .env.example if there is none
    5. tries one Bloomberg request (the Terminal must be logged in for this check)
    6. puts a shortcut to fastdata.cmd on the desktop
  Your other Python installations are not touched.
#>
param([switch]$NoShortcut)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$env:UV_PYTHON = "cpython-3.12-windows-x86_64-none"   # blpapi only exists for x64 Windows
$Problems = New-Object System.Collections.Generic.List[string]

function Step([string]$Text) {
    Write-Host ""
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Problem([string]$Text) {
    Write-Host "  !! $Text" -ForegroundColor Yellow
    $Problems.Add($Text)
}

# Runs a program and shows its output; returns its exit code.
function Invoke-Native([string]$Exe, [string[]]$ArgList) {
    $ErrorActionPreference = "Continue"   # programs writing to stderr must not stop the script
    & $Exe @ArgList 2>&1 | ForEach-Object { Write-Host "    $_" }
    return $LASTEXITCODE
}

Write-Host "fastdata install in $Root"

# --- 1. uv ----------------------------------------------------------------------------
Step "uv"
$uvDir = Join-Path $env:USERPROFILE ".local\bin"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    if (-not (Test-Path (Join-Path $uvDir "uv.exe"))) {
        Write-Host "  installing uv for this user"
        Invoke-Native "powershell" @("-ExecutionPolicy", "Bypass", "-NoProfile", "-Command",
                                     "irm https://astral.sh/uv/install.ps1 | iex") | Out-Null
    }
    $env:Path = "$uvDir;$env:Path"
}
if ((Invoke-Native "uv" @("--version")) -ne 0) { throw "uv is not available." }

# --- 2. Python and packages -----------------------------------------------------------
Step "x64 Python 3.12 and the packages from uv.lock"
if ((Invoke-Native "uv" @("sync", "--frozen")) -ne 0) {
    throw "uv sync failed (see above). If .venv was made with another Python, delete .venv and run this again."
}

# --- 3. Checks ------------------------------------------------------------------------
Step "Checks"
$platform = (& uv run --frozen --no-sync python -c "import sysconfig; print(sysconfig.get_platform())" | Out-String).Trim()
Write-Host "  Python platform: $platform"
if ($platform -ne "win-amd64") {
    Problem "Python is $platform, not win-amd64. Delete the .venv folder and run this script again."
}
# Import app first, as the server does: it lets polars load under x64 emulation on ARM.
$check = "import app, polars as pl, blpapi; print('polars', pl.__version__, '/ blpapi', blpapi.__version__, '/ sum', pl.DataFrame({'a': [1, 2]})['a'].sum())"
if ((Invoke-Native "uv" @("run", "--frozen", "--no-sync", "python", "-c", $check)) -ne 0) {
    Problem "polars or blpapi does not load (see above)."
}

# --- 4. Settings ----------------------------------------------------------------------
Step "Settings (.env)"
if (Test-Path (Join-Path $Root ".env")) {
    Write-Host "  .env exists, left as it is"
} else {
    Copy-Item (Join-Path $Root ".env.example") (Join-Path $Root ".env")
    Write-Host "  created .env from .env.example"
}
if (-not (Select-String -Path (Join-Path $Root ".env") -Pattern "^\s*GIE_KEY\s*=\s*\S" -Quiet)) {
    Problem "GIE_KEY is empty in .env; the GIE endpoints answer 503 until you add your key."
}

# --- 5. Bloomberg -----------------------------------------------------------------------
Step "Bloomberg (one request; the Terminal must be running and logged in)"
if ((Invoke-Native "uv" @("run", "--frozen", "--no-sync", "python", "scripts\check_bbg.py")) -ne 0) {
    Problem "The Bloomberg check failed. Log in to the Terminal and run: uv run --no-sync python scripts\check_bbg.py"
}

# --- 6. Shortcut ----------------------------------------------------------------------
if (-not $NoShortcut) {
    Step "Desktop shortcut"
    $desktop = [Environment]::GetFolderPath("Desktop")
    $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop "fastdata.lnk"))
    $shortcut.TargetPath = Join-Path $Root "fastdata.cmd"
    $shortcut.WorkingDirectory = $Root
    $shortcut.Description = "Start the fastdata server"
    $shortcut.Save()
    Write-Host "  $desktop\fastdata.lnk"
}

# --- Summary ----------------------------------------------------------------------------
Step "Summary"
if ($Problems.Count -eq 0) {
    Write-Host "  Everything is ready." -ForegroundColor Green
} else {
    $Problems | ForEach-Object { Write-Host "  - $_" -ForegroundColor Yellow }
}
Write-Host ""
Write-Host "  Start the server: double-click fastdata.cmd (or the desktop shortcut)."
Write-Host "  The first start may bring up a Windows Security prompt for python.exe:"
Write-Host "  allow it on private networks, as for the old server."
