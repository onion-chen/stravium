<#
.SYNOPSIS
  检查 stravium 本机前置容器与四个业务服务的运行状态（只读探活），可选执行最小契约冒烟检查。

.PARAMETER Smoke
  启用后追加校验四服务健康探针与核心只读接口连通性，任一失败时退出码返回 1。

.PARAMETER TimeoutSec
  单个 HTTP 请求的超时时间（秒），默认 2。
#>
param(
  [switch]$Smoke,
  [int]$TimeoutSec = 2
)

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
  param([string]$Url, [int]$Sec = $TimeoutSec)
  try {
    $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $Sec -ErrorAction Stop
    return "UP ($($resp.StatusCode))"
  } catch {
    return 'DOWN'
  }
}

function Test-SmokeCheck {
  param(
    [string]$Label,
    [string]$Url,
    [int]$ExpectedStatus = 200,
    [bool]$ExpectEnvelopeCodeZero = $false,
    [int]$Sec = $TimeoutSec
  )
  try {
    $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $Sec -ErrorAction Stop
    $status = [int]$resp.StatusCode
    if ($status -ne $ExpectedStatus) {
      return @{ Ok = $false; Label = $Label; Detail = "HTTP $status, expected $ExpectedStatus ($Url)" }
    }
    if ($ExpectEnvelopeCodeZero) {
      $json = $resp.Content | ConvertFrom-Json -ErrorAction Stop
      if ($null -eq $json -or $json.code -ne 0) {
        return @{ Ok = $false; Label = $Label; Detail = "unexpected envelope code=$($json.code) ($Url)" }
      }
    }
    return @{ Ok = $true; Label = $Label; Detail = "$status OK ($Url)" }
  } catch {
    $webResp = $_.Exception.Response
    if ($null -ne $webResp -and [int]$webResp.StatusCode -eq $ExpectedStatus) {
      return @{ Ok = $true; Label = $Label; Detail = "$ExpectedStatus OK (auth guard active) ($Url)" }
    }
    return @{ Ok = $false; Label = $Label; Detail = "$($_.Exception.Message) ($Url)" }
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

if ($Smoke) {
  Write-Host ''
  Write-Host '=== 本机最小契约冒烟检查 ===' -ForegroundColor Cyan
  $checks = @(
    @{ Label = 'console-server ping';      Url = 'http://127.0.0.1:8081/api/v1/ping';         Status = 200; Envelope = $true },
    @{ Label = 'console-server layers';    Url = 'http://127.0.0.1:8081/api/v1/open/layers';  Status = 200; Envelope = $true },
    @{ Label = 'console-server catalog401';Url = 'http://127.0.0.1:8081/api/v1/open/catalog'; Status = 401; Envelope = $false },
    @{ Label = 'map-server healthz';       Url = 'http://127.0.0.1:8082/healthz';             Status = 200; Envelope = $false },
    @{ Label = 'processor healthz';        Url = 'http://127.0.0.1:9090/healthz';             Status = 200; Envelope = $false },
    @{ Label = 'processor readyz';         Url = 'http://127.0.0.1:9090/readyz';              Status = 200; Envelope = $false },
    @{ Label = 'console-web index';        Url = 'http://127.0.0.1:5173/';                    Status = 200; Envelope = $false },
    @{ Label = 'console-web api proxy';    Url = 'http://127.0.0.1:5173/api/v1/ping';         Status = 200; Envelope = $true }
  )
  $passed = 0
  $failed = 0
  foreach ($chk in $checks) {
    $res = Test-SmokeCheck -Label $chk.Label -Url $chk.Url -ExpectedStatus $chk.Status -ExpectEnvelopeCodeZero $chk.Envelope
    if ($res.Ok) {
      $passed += 1
      Write-Host ("  [PASS] {0,-24} {1}" -f $res.Label, $res.Detail) -ForegroundColor Green
    } else {
      $failed += 1
      Write-Host ("  [FAIL] {0,-24} {1}" -f $res.Label, $res.Detail) -ForegroundColor Red
    }
  }
  Write-Host ("  汇总：{0} 通过 / {1} 失败（共 {2} 项）" -f $passed, $failed, ($passed + $failed)) -ForegroundColor ($(if ($failed -eq 0) { 'Green' } else { 'Yellow' }))
  if ($failed -gt 0) {
    exit 1
  }
}
