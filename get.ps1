# MedShift bootstrap.
#
# Deliberately ASCII-only and saved without a byte-order mark, because this is
# the file people pipe into Invoke-Expression:
#
#   irm .../get.ps1 | iex
#
# Invoke-RestMethod keeps a BOM at the head of the string it returns, and a BOM
# sitting in front of the first token stops PowerShell recognising that token —
# a leading block comment stops being a comment and the parse fails before a
# single line runs.
#
# install.ps1 cannot drop its BOM: Windows PowerShell reads a BOM-less script
# as ANSI, which mangles every Hebrew character in it. So it stays a file, and
# this bootstrap fetches it and runs it as one.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Url = 'https://raw.githubusercontent.com/MatanCH2020/medshift/main/install.ps1'
$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) 'medshift-install.ps1'

Write-Host ''
Write-Host '  MedShift' -ForegroundColor Cyan
Write-Host '  fetching installer...' -ForegroundColor DarkGray

try {
    Invoke-WebRequest -Uri $Url -OutFile $Tmp -UseBasicParsing
} catch {
    Write-Host "  Download failed: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host '  Check the internet connection and try again.' -ForegroundColor Yellow
    return
}

try {
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $Tmp @args
} finally {
    Remove-Item -LiteralPath $Tmp -Force -ErrorAction SilentlyContinue
}
