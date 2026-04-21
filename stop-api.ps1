param(
  [int]$Port = 8000
)

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPath = [regex]::Escape((Join-Path $Root "server.py"))

$PortProcessIds = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
  Select-Object -ExpandProperty OwningProcess -Unique

$ServerProcessIds = Get-CimInstance Win32_Process -Filter "name = 'python.exe'" |
  Where-Object {
    $_.CommandLine -match $ServerPath -and
    $_.CommandLine -match "--port\s+$Port"
  } |
  Select-Object -ExpandProperty ProcessId -Unique

$ProcessIds = @($PortProcessIds) + @($ServerProcessIds) | Sort-Object -Unique
if (-not $ProcessIds) {
  Write-Output "No Offline Mock API process found for port $Port."
  exit 0
}

foreach ($ProcessId in $ProcessIds) {
  $Process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
  if (-not $Process) {
    continue
  }

  Stop-Process -Id $ProcessId -Force
  Write-Output "Stopped process $ProcessId ($($Process.ProcessName)) on port $Port."
}
