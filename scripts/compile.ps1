# Compile an EA with the LOCAL Windows MetaEditor (never on a VPS/Wine).
# MetaEditor exits 1 even on success - the log's "Result:" line is the truth.
#
# Usage:
#   .\scripts\compile.ps1 -Source .\mt5\TS_AquaGuard_v1.mq5
#   .\scripts\compile.ps1 -Source .\mt5\ICT_TurtleSoup.mq5 -MetaEditor "C:\Program Files\MetaTrader 5\metaeditor64.exe"
param(
    [Parameter(Mandatory = $true)][string]$Source,
    [string]$MetaEditor = ""
)
$ErrorActionPreference = "Stop"

if (-not $MetaEditor) {
    $candidates = @(
        "C:\Program Files\MetaTrader 5\metaeditor64.exe",
        "$env:LOCALAPPDATA\Programs\MetaTrader 5\metaeditor64.exe"
    )
    $MetaEditor = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $MetaEditor -or -not (Test-Path $MetaEditor)) {
    throw "MetaEditor not found. Pass -MetaEditor <path to metaeditor64.exe>."
}
$src = (Resolve-Path $Source).Path
$log = [IO.Path]::ChangeExtension($src, "compile.log")

& $MetaEditor "/compile:`"$src`"" "/log:`"$log`""
Start-Sleep -Seconds 2
if (-not (Test-Path $log)) { throw "compile log not produced: $log" }
$result = Get-Content $log | Select-String "Result:" | Select-Object -Last 1
Write-Output $result.Line
if ($result.Line -notmatch "0 errors, 0 warnings") { exit 1 }
$ex5 = [IO.Path]::ChangeExtension($src, "ex5")
$hash = (Get-FileHash $ex5 -Algorithm SHA256).Hash.ToLower()
Write-Output "EX5: $ex5 $((Get-Item $ex5).Length) bytes sha256=$hash"
