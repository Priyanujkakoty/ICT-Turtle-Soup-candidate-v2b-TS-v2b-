param(
    [Parameter(Mandatory=$true)][string]$Expert,
    [Parameter(Mandatory=$true)][string]$Symbol,
    [Parameter(Mandatory=$true)][string]$From,
    [Parameter(Mandatory=$true)][string]$To,
    [string]$Model = "0",
    [string]$Period = "M15",
    [hashtable]$Inputs = @{},
    [string]$Tag = "run",
    [int]$TimeoutMin = 180,
    [string]$TerminalPath = "C:\Program Files\MetaTrader 5\terminal64.exe",
    [string]$WorkDir = "$env:TEMP\mt5wf"
)

$ErrorActionPreference = "Stop"
$termExe = $TerminalPath
$work = $WorkDir
New-Item -ItemType Directory -Force -Path $work | Out-Null

$ini = Join-Path $work "$Tag.ini"
$report = Join-Path $work "$Tag"
$log = Join-Path $work "$Tag.terminal.log"

$lines = @(
    "[Tester]",
    "Expert=$Expert",
    "Symbol=$Symbol",
    "Period=$Period",
    "Model=$Model",
    "Optimization=0",
    "FromDate=$From",
    "ToDate=$To",
    "ForwardMode=0",
    "Deposit=10000",
    "Currency=USD",
    "Leverage=1:100",
    "ExecutionMode=0",
    "Visual=0",
    "Report=$report",
    "ReplaceReport=1",
    "ShutdownTerminal=1",
    "UseLocal=1",
    "UseRemote=0",
    "UseCloud=0",
    "UseLocal=1",
    "TesterTab=Settings"
)
if ($Inputs.Count -gt 0) {
    $lines += "[TesterInputs]"
    foreach ($k in $Inputs.Keys) { $lines += "$k=$($Inputs[$k])" }
}
$lines | Set-Content -Path $ini -Encoding ASCII

# The tester runs in its own instance; an attached terminal blocks /config.
Get-Process terminal64 -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 3
Get-Process metatester64 -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Seconds 1

$sw = [Diagnostics.Stopwatch]::StartNew()
$proc = Start-Process -FilePath $termExe -ArgumentList "/config:`"$ini`"" -PassThru
$exited = $proc.WaitForExit($TimeoutMin * 60 * 1000)
$sw.Stop()

if (-not $exited) {
    Write-Output "TIMEOUT after $([math]::Round($sw.Elapsed.TotalMinutes,1)) min"
    Get-Process terminal64 -ErrorAction SilentlyContinue | Stop-Process -Force
} else {
    Write-Output "exit $($proc.ExitCode) in $([math]::Round($sw.Elapsed.TotalMinutes,2)) min"
}

$found = Get-ChildItem $work -Filter "$Tag*" | Where-Object { $_.Extension -in ".htm", ".html", ".xml" }
if ($found) { $found | ForEach-Object { Write-Output "report: $($_.FullName)  $($_.Length) bytes" } }
else { Write-Output "no report file produced" }
