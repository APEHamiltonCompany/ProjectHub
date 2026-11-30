@echo off
cd /d "%~dp0"
set "PORT=8765"
set "PYEXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"
for /f "usebackq delims=" %%p in (`"%PYEXE%" -c "import yaml;c=yaml.safe_load(open('tracker/config.yaml',encoding='utf-8')) or {};print(int((c.get('hub') or {}).get('port') or 8765))" 2^>nul`) do set "PORT=%%p"

echo Restarting Project Hub ...
powershell.exe -NoProfile -NonInteractive -Command ^
  "$port = %PORT%; $root = '%~dp0';" ^
  "function HubProcs { Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python' -and $_.CommandLine -match 'tracker\.hub' } };" ^
  "function HubPort { foreach ($p in HubProcs) { if ($p.CommandLine -match '--port[ =](\d+)') { return [int]$Matches[1] }; $c = Get-NetTCPConnection -OwningProcess $p.ProcessId -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($c) { return [int]$c.LocalPort } }; return $null };" ^
  "$running = HubPort; if ($running) { $port = $running; Write-Host ('  found running hub on port ' + $port) };" ^
  "Stop-ScheduledTask -TaskName ProjectHub -ErrorAction SilentlyContinue;" ^
  "HubProcs | ForEach-Object { Write-Host ('  stopping PID ' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "for ($i = 0; $i -lt 20 -and (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 500 };" ^
  "if (Get-ScheduledTask -TaskName ProjectHub -ErrorAction SilentlyContinue) { Start-ScheduledTask -TaskName ProjectHub; Write-Host '  started scheduled task ProjectHub' }" ^
  "else { $pyw = Join-Path $root '.venv\Scripts\pythonw.exe'; if (-not (Test-Path $pyw)) { $pyw = 'pythonw.exe' }; Start-Process -FilePath $pyw -ArgumentList '-m','tracker.hub' -WorkingDirectory $root -WindowStyle Hidden; Write-Host '  started pythonw -m tracker.hub' };" ^
  "$ok = $false; for ($i = 0; $i -lt 60 -and -not $ok; $i++) { Start-Sleep -Milliseconds 500; $found = HubPort; if ($found) { $port = $found }; try { $ok = (Invoke-WebRequest ('http://127.0.0.1:' + $port + '/api/status') -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch {} };" ^
  "if ($ok) { Start-Process ('http://localhost:' + $port + '/'); Write-Host ('Hub is up on port ' + $port + '. Opened in your browser.'); exit 0 } else { Write-Host 'Hub did not answer within 30 seconds. Check output\hub.log'; exit 1 }"
if errorlevel 1 (
  pause
) else (
  timeout /t 3 >nul
)
