<#
.SYNOPSIS
  检查 gis-platform 本机前置容器与四个业务服务的运行状态（只读探活）。
#>

function Test-TcpPort {
  param([string]$HostName, [int]$Port, [int]$TimeoutMs = 800)
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $client.BeginConnect($HostName, $Port, $null, $null)
    if ($iar.AsyncWaitHandle.WaitOne($TimeoutMs, $false) -and $client.Connected) {
      $client.EndConnect($iar)
      return $true
    }
    return $false
  } catch {
    return $false
  } finally {
    $client.Close()
  }
}

function Test-HttpEndpoint {
  param([string]$Url, [int]$TimeoutSec = 2)
  try {
    $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSec -ErrorAction Stop
    return "UP ($($resp.StatusCode))"
  } catch {
    return 'DOWN'
  }
}

Write-Host '=== Docker 前置容器 ===' -ForegroundColor Cyan
$containers = @('gis-dev-postgis', 'gis-dev-rustfs', 'gis-dev-redis', 'gis-dev-rabbitmq')
if (Get-Command docker -ErrorAction SilentlyContinue) {
  $running = docker ps --format '{{.Names}}|{{.Status}}' 2>$null
  $map = @{}
  foreach ($line in $running) {
    $parts = $line -split '\|', 2
    if ($parts.Length -eq 2) { $map[$parts[0]] = $parts[1] }
  }
  foreach ($c in $containers) {
    if ($map.ContainsKey($c)) {
      Write-Host ("  [UP]   {0,-20} {1}" -f $c, $map[$c]) -ForegroundColor Green
    } else {
      Write-Host ("  [DOWN] {0,-20} not running" -f $c) -ForegroundColor Yellow
    }
  }
} else {
  Write-Host '  [SKIP] docker CLI not found' -ForegroundColor Yellow
}

Write-Host ''
Write-Host '=== 本机四服务探活 ===' -ForegroundColor Cyan
$services = @(
  @{ Name = 'console-server'; Url = 'http://127.0.0.1:8081/api/v1/ping'; Port = 8081 },
  @{ Name = 'map-server';     Url = 'http://127.0.0.1:8082/healthz';     Port = 8082 },
  @{ Name = 'processor';      Url = 'http://127.0.0.1:9090/healthz';     Port = 9090 },
  @{ Name = 'console-web';    Url = 'http://127.0.0.1:5173/';            Port = 5173 }
)
foreach ($s in $services) {
  $http = Test-HttpEndpoint -Url $s.Url
  if ($http -eq 'DOWN' -and (Test-TcpPort -HostName '127.0.0.1' -Port $s.Port)) {
    Write-Host ("  [PORT] {0,-16} :{1} listening (HTTP probe failed: {2})" -f $s.Name, $s.Port, $s.Url) -ForegroundColor Yellow
  } elseif ($http -eq 'DOWN') {
    Write-Host ("  [DOWN] {0,-16} :{1} ({2})" -f $s.Name, $s.Port, $s.Url) -ForegroundColor DarkGray
  } else {
    Write-Host ("  [{0}] {1,-16} :{2} ({3})" -f $http, $s.Name, $s.Port, $s.Url) -ForegroundColor Green
  }
}
