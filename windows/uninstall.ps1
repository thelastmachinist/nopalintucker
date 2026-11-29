# Removes the nopalintucker sandbox: DELETES the distro and everything in it (tickets, findings,
# transcripts, keys), plus the Start menu entries. Export/sync anything you want to keep first.
#   powershell -ExecutionPolicy Bypass -File windows\uninstall.ps1
param([string]$Distro = "nopalintucker")
$answer = Read-Host "This permanently deletes the '$Distro' WSL distro and all its data. Type the name to confirm"
if ($answer -ne $Distro) { Write-Host "Cancelled."; exit 1 }
wsl.exe --terminate $Distro 2>$null | Out-Null
wsl.exe --unregister $Distro
Remove-Item -Recurse -Force (Join-Path ([Environment]::GetFolderPath("Programs")) "nopalintucker") -ErrorAction SilentlyContinue
Remove-Item -Force (Join-Path ([Environment]::GetFolderPath("Desktop")) "nopalintucker.lnk") -ErrorAction SilentlyContinue
Write-Host "Removed."
