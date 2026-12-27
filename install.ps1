# Installs Ragnarok voice agent on Windows and puts a shortcut on the Desktop.
#   powershell -ExecutionPolicy Bypass -File install.ps1              # install
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Startup     # also listen in the background from sign-in
param([switch]$Startup, [switch]$SkipModels, [switch]$NoVision, [string]$Model = "llama3.1:8b")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed. Read the message above." } }

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.10+ is missing. Install it from https://www.python.org/downloads/ and tick 'Add to PATH'."
}
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"; Check "Python version check (3.10 or newer needed)"

Write-Host "Installing Ragnarok (a few minutes)..."
if (-not (Test-Path ".venv")) { python -m venv .venv; Check "Creating the environment" }
& .\.venv\Scripts\python.exe -m pip install --quiet -e ".[voice,fast,docs]"; Check "pip install"
New-Item -ItemType Directory -Force "$HOME\Documents\Study" | Out-Null

if (-not $SkipModels) {
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) {
        throw "Ollama is missing. Install it from https://ollama.com/download and run this again."
    }
    Write-Host "Downloading models (about 8 GB the first time, 5 GB with -NoVision)..."
    ollama pull $Model; Check "Downloading $Model"
    ollama pull nomic-embed-text; Check "Downloading nomic-embed-text"
    if (-not $NoVision) { ollama pull qwen2.5vl:3b; Check "Downloading qwen2.5vl:3b" }
    if ($Model -ne "llama3.1:8b") { [Environment]::SetEnvironmentVariable("RAGNAROK_CHAT_MODEL", $Model, "User") }
}

# One data folder for every terminal and shortcut. An existing setting is kept.
if (-not [Environment]::GetEnvironmentVariable("RAGNAROK_HOME", "User")) {
    [Environment]::SetEnvironmentVariable("RAGNAROK_HOME", (Join-Path $PSScriptRoot "data"), "User")
}

function New-Shortcut($folder, $arguments, $window = 1) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $folder "Ragnarok Voice.lnk"))
    $link.TargetPath = Join-Path $PSScriptRoot ".venv\Scripts\ragnarok.exe"
    $link.Arguments = $arguments
    $link.WorkingDirectory = $PSScriptRoot
    $link.WindowStyle = $window      # 7 = start minimized
    $link.Save()
}
New-Shortcut ([Environment]::GetFolderPath("Desktop")) "voice"
# Wake word: a minimized window at sign-in. It stays reachable on the taskbar for typed approvals.
if ($Startup) { New-Shortcut ([Environment]::GetFolderPath("Startup")) "voice --wake" 7 }

Write-Host "Done. Double-click 'Ragnarok Voice' on your Desktop."
