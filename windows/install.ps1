# nopalintucker sandbox installer (Windows 11 + WSL 2).
#
# Creates a SEPARATE WSL distro named "nopalintucker" (your other distros are not touched), locks it
# away from your Windows files, installs the harness inside it, and adds Start menu entries:
#   nopalintucker        -> starts the GUI in the background and opens it in your browser
#   Stop nopalintucker   -> shuts the sandbox down
# plus a Desktop shortcut for starting it (skip with -NoDesktopShortcut).
#
# Run from PowerShell:  powershell -ExecutionPolicy Bypass -File windows\install.ps1
# Note: .wslconfig settings (memory, networking, firewall, GUI apps) are global to WSL; this doesn't change them.

param(
    [string]$Distro   = "nopalintucker",
    [string]$Location = "$env:USERPROFILE\WSL\nopalintucker",
    [string]$Repo     = "https://github.com/thelastmachinist/nopalintucker.git",
    [string]$Base     = "Ubuntu-24.04",
    [int]$Port        = 8765,
    [switch]$NoDesktopShortcut
)
# Not "Stop": Windows PowerShell treats any stderr from wsl.exe (apt/pip warnings) as an error.
# Exit codes are checked explicitly instead.
$ErrorActionPreference = "Continue"
$env:WSL_UTF8 = "1"

function Test-Distro($name) { (wsl.exe -l -q) -replace "`0", "" | Where-Object { $_.Trim() -eq $name } }

if (Test-Distro $Distro) {
    Write-Host "Distro '$Distro' already exists; re-running setup inside it."
} else {
    Write-Host "Installing a new $Base as '$Distro' at $Location ..."
    wsl.exe --install $Base --name $Distro --location $Location --no-launch
    if ($LASTEXITCODE -ne 0) { throw "wsl --install failed ($LASTEXITCODE)" }
}

Write-Host "Running setup inside the sandbox (as root) ..."
# Pass the script as base64 on the command line: piping text from Windows PowerShell can prepend a BOM.
$script = (Get-Content -Raw (Join-Path $PSScriptRoot "..\sandbox\setup-inside.sh")) -replace "`r`n", "`n"
$b64 = [Convert]::ToBase64String([System.Text.UTF8Encoding]::new($false).GetBytes($script))
wsl.exe -d $Distro -u root -- bash -c "echo $b64 | base64 -d > /tmp/setup.sh && bash /tmp/setup.sh '$Repo'; rc=`$?; rm -f /tmp/setup.sh; exit `$rc"
if ($LASTEXITCODE -ne 0) { throw "setup inside the sandbox failed ($LASTEXITCODE)" }

Write-Host "Restarting the sandbox so the lockdown in /etc/wsl.conf applies ..."
wsl.exe --terminate $Distro | Out-Null

# ---- Start menu entries (+ a Desktop shortcut to start it, unless -NoDesktopShortcut)
$dir = Join-Path ([Environment]::GetFolderPath("Programs")) "nopalintucker"
New-Item -ItemType Directory -Force $dir | Out-Null
$ws = New-Object -ComObject WScript.Shell

$launch = "Start-Process wsl.exe -ArgumentList '-d $Distro -u tf --cd ~ -- bash /home/tf/nopalintucker/sandbox/start.sh' -WindowStyle Hidden; " +
          "foreach(`$i in 1..90){ try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:$Port/api/tickets -TimeoutSec 2 | Out-Null; break } catch { Start-Sleep -Milliseconds 700 } }; " +
          "Start-Process http://127.0.0.1:$Port"
$lnk = $ws.CreateShortcut((Join-Path $dir "nopalintucker.lnk"))
$lnk.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$lnk.Arguments = "-NoProfile -WindowStyle Hidden -Command `"$launch`""
$lnk.WindowStyle = 7
$lnk.IconLocation = "$env:SystemRoot\System32\shell32.dll,22"
$lnk.Description = "Start the nopalintucker sandbox and open its GUI"
$lnk.Save()

$stop = $ws.CreateShortcut((Join-Path $dir "Stop nopalintucker.lnk"))
$stop.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$stop.Arguments = "-NoProfile -WindowStyle Hidden -Command `"wsl.exe --terminate $Distro`""
$stop.WindowStyle = 7
$stop.IconLocation = "$env:SystemRoot\System32\shell32.dll,27"
$stop.Description = "Shut down the nopalintucker sandbox"
$stop.Save()

if (-not $NoDesktopShortcut) {
    Copy-Item (Join-Path $dir "nopalintucker.lnk") (Join-Path ([Environment]::GetFolderPath("Desktop")) "nopalintucker.lnk") -Force
}

Write-Host ""
Write-Host "Done. Double-click 'nopalintucker' on your Desktop (or find it in the Start menu)."
