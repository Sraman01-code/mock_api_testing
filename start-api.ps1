param(
  [string]$HostName = "127.0.0.1",
  [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Server = Join-Path $Root "server.py"

$Existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Existing) {
  Write-Output "API is already listening at http://$HostName`:$Port"
  Write-Output "Owning process id: $($Existing.OwningProcess)"
  exit 0
}

$Python = (Get-Command python -ErrorAction Stop).Source
$Process = Start-Process `
  -FilePath $Python `
  -ArgumentList @($Server, "--host", $HostName, "--port", $Port) `
  -WorkingDirectory $Root `
  -WindowStyle Hidden `
  -PassThru

for ($i = 0; $i -lt 20; $i++) {
  Start-Sleep -Milliseconds 250
  try {
    $Health = Invoke-RestMethod -Uri "http://$HostName`:$Port/api/health" -TimeoutSec 2
    if ($Health.status -eq "ok") {
      Write-Output "Offline Mock API started."
      Write-Output "Process id: $($Process.Id)"
      Write-Output "Base URL: http://$HostName`:$Port"
      Write-Output "Docs: http://$HostName`:$Port/docs"
      Write-Output "OpenAPI: http://$HostName`:$Port/openapi.json"
      exit 0
    }
  } catch {
    if (-not (Get-Process -Id $Process.Id -ErrorAction SilentlyContinue)) {
      break
    }
  }
}

Write-Error "API did not start. Run 'python server.py --host $HostName --port $Port' to see startup errors."
