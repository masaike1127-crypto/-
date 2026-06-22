param(
  [int]$Port = 7870,
  [int]$IntervalSeconds = 15
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$watchdogScript = Join-Path $scriptDir "peer_support_watchdog.py"
$target = "$env:WINDIR\pyw.exe"
$arguments = "`"$watchdogScript`" --port $Port --interval $IntervalSeconds"
$runKeyPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$runValueName = "WoXiangHeNiLiaoLiaoLocalServer"
$runValue = "`"$target`" $arguments"

Set-ItemProperty -Path $runKeyPath -Name $runValueName -Value $runValue
Start-Process `
  -FilePath $target `
  -ArgumentList $arguments `
  -WorkingDirectory (Split-Path -Parent $scriptDir) `
  -WindowStyle Hidden

Write-Output "Installed HKCU startup watchdog: $runValueName"
Write-Output "URL: http://127.0.0.1:$Port/"
