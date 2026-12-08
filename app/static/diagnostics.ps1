$ErrorActionPreference = "Continue"
$out = Join-Path ([Environment]::GetFolderPath("Desktop")) "Transcribe-diagnostics.txt"
try { Start-Transcript -Path $out -Force | Out-Null } catch {}
"=== Windows ==="
Get-ComputerInfo | Select-Object WindowsProductName, WindowsEditionId, OsBuildNumber, OsArchitecture | Format-List
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, OperatingSystemSKU | Format-List
"=== Antivirus ==="
Get-CimInstance -Namespace root\SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction SilentlyContinue | Select-Object displayName, productState | Format-Table -AutoSize
"=== DeviceGuard / WDAC ==="
Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction SilentlyContinue | Format-List *
"=== CI Policy (Smart App Control / WDAC) ==="
Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -ErrorAction SilentlyContinue | Format-List
"=== CodeIntegrity events ==="
Get-WinEvent -LogName "Microsoft-Windows-CodeIntegrity/Operational" -MaxEvents 10 -ErrorAction SilentlyContinue | Format-Table TimeCreated, Id, Message -Wrap
"=== AppLocker ==="
try { Get-AppLockerPolicy -Effective -Xml } catch { "AppLocker: $($_.Exception.Message)" }
"=== WSL / Docker ==="
wsl --status
docker --version
"=== Transcribe processes / port ==="
Get-Process Transcribe -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, Path | Format-Table -AutoSize
Get-NetTCPConnection -LocalPort 8765 -ErrorAction SilentlyContinue | Format-Table -AutoSize
"=== Downloads ==="
Get-ChildItem "$env:USERPROFILE\Desktop", "$env:USERPROFILE\Downloads" -Filter "Transcribe*" -ErrorAction SilentlyContinue | Select-Object FullName, Length, LastWriteTime | Format-Table -AutoSize
try { Stop-Transcript | Out-Null } catch {}
""
"Готово. Файл: $out"
try { Start-Process notepad.exe $out } catch {}
