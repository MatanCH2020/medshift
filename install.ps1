<#
    MedShift — installer.

    Run it two ways:

      One line, on a machine that has nothing yet:
        irm https://raw.githubusercontent.com/MatanCH2020/medshift/main/install.ps1 | iex

      Or double-click install.bat inside a copy of the repository.

    It installs whatever is missing (Python, Git), creates an isolated
    environment, and puts a shortcut on the desktop. Nothing is installed
    system-wide except the runtimes themselves.
#>

param(
    # Skips the "launch now?" question — for unattended installs and for
    # testing, where a blocking prompt would hang the run.
    [switch]$Silent,
    # Install somewhere other than %LOCALAPPDATA%\Programs\MedShift.
    [string]$Destination
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$Repo      = 'https://github.com/MatanCH2020/medshift.git'
$AppName   = 'MedShift'
$InstallTo = if ($Destination) { $Destination } else { Join-Path $env:LOCALAPPDATA 'Programs\MedShift' }
$MinPython = [version]'3.11'

function Say($text, $colour = 'White') { Write-Host $text -ForegroundColor $colour }
function Step($text) { Say "`n==> $text" 'Cyan' }
function Ok($text)   { Say "    $text" 'Green' }
function Warn($text) { Say "    $text" 'Yellow' }

function Test-Command($name) {
    return [bool](Get-Command $name -ErrorAction SilentlyContinue)
}

function Update-Path {
    # A freshly installed tool is not on PATH until the shell is reloaded.
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
                [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Install-With-Winget($id, $label) {
    if (-not (Test-Command winget)) {
        throw "$label חסר, ו-winget אינו זמין במחשב הזה. התקן $label ידנית ונסה שוב."
    }
    Warn "$label לא נמצא — מתקין אוטומטית..."
    winget install --id $id --exact --silent --accept-source-agreements --accept-package-agreements | Out-Null
    Update-Path
}

function Get-Python {
    foreach ($candidate in @('python', 'python3')) {
        if (Test-Command $candidate) {
            try {
                $raw = & $candidate -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
                if ($raw -and ([version]$raw) -ge $MinPython) { return (Get-Command $candidate).Source }
            } catch { }
        }
    }
    if (Test-Command py) {
        try {
            $raw = & py -3 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
            if ($raw -and ([version]$raw) -ge $MinPython) { return (Get-Command py).Source }
        } catch { }
    }
    return $null
}

# ---------------------------------------------------------------- banner

Say ""
Say "  MedShift — התקנה" 'Cyan'
Say "  ניהול ושיבוץ תורנויות" 'DarkGray'
Say "  ------------------------------------------------" 'DarkGray'

# ---------------------------------------------------------------- python

Step "בודק Python"
$python = Get-Python
if (-not $python) {
    Install-With-Winget 'Python.Python.3.13' 'Python'
    $python = Get-Python
    if (-not $python) {
        throw "Python הותקן אך לא נמצא ב-PATH. סגור את החלון, פתח חדש והרץ שוב."
    }
}
Ok "נמצא: $python"

# ---------------------------------------------------------------- source

Step "מביא את קוד המקור"
$here = if ($PSScriptRoot) { $PSScriptRoot } else { $null }
$fromRepo = $here -and (Test-Path (Join-Path $here 'pyproject.toml'))

if ($fromRepo) {
    $InstallTo = $here
    Ok "משתמש בעותק המקומי: $InstallTo"
} else {
    if (-not (Test-Command git)) { Install-With-Winget 'Git.Git' 'Git' }
    if (Test-Path (Join-Path $InstallTo '.git')) {
        Ok "מעדכן התקנה קיימת ב-$InstallTo"
        git -C $InstallTo pull --ff-only | Out-Null
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path $InstallTo) | Out-Null
        Ok "מוריד ל-$InstallTo"
        git clone --depth 1 $Repo $InstallTo | Out-Null
    }
}

# ---------------------------------------------------------------- venv

Step "מכין סביבה מבודדת"
$venv = Join-Path $InstallTo '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    & $python -m venv $venv
}
Ok "מוכן"

Step "מתקין תלויות (עשוי לקחת דקה)"
& $venvPython -m pip install --quiet --upgrade pip
# Dependencies only. The application runs from this folder rather than being
# built and installed as a package, so there is no wheel build to fail on a
# machine we have never seen.
& $venvPython -m pip install --quiet -r (Join-Path $InstallTo 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw "התקנת התלויות נכשלה." }
Ok "הותקנו: ortools, fastapi, uvicorn, pyluach"

Step "בודק שהמערכת עולה"
& $venvPython -c "import ortools.sat.python.cp_model, fastapi, uvicorn, pyluach; print('ok')" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "התלויות הותקנו אך אינן נטענות. נסה להריץ את ההתקנה שוב." }
Ok "כל הרכיבים נטענים"

# ---------------------------------------------------------------- launcher

Step "יוצר קיצור דרך"
# Straight to pythonw.exe, which is the console-less interpreter. An
# intermediate .vbs launcher only adds a file that Windows Script Host refuses
# to run if it happens to carry a byte-order mark.
$launcher = Join-Path $venv 'Scripts\pythonw.exe'
$entry = Join-Path $InstallTo 'run.py'

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'),
                      (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $folder "$AppName.lnk"))
    $lnk.TargetPath       = $launcher
    $lnk.Arguments        = """$entry"""
    $lnk.WorkingDirectory = $InstallTo
    $lnk.Description      = 'MedShift — ניהול תורנויות'
    $lnk.IconLocation     = "$launcher,0"
    $lnk.Save()
}
Ok "קיצור דרך נוצר בשולחן העבודה ובתפריט התחל"

# ---------------------------------------------------------------- done

$dataDir = Join-Path $env:APPDATA 'MedShift'
Say ""
Say "  ------------------------------------------------" 'DarkGray'
Say "  ההתקנה הושלמה" 'Green'
Say ""
Say "  הפעלה : קיצור הדרך «MedShift» בשולחן העבודה" 'White'
Say "  נתונים: $dataDir" 'DarkGray'
Say "  גיבוי  : $dataDir\backups (אוטומטי בכל הפעלה)" 'DarkGray'
Say ""

if ($Silent) { return }

# A host with no console to read from must not turn a finished install into an
# error on the very last line.
try { $answer = Read-Host "  להפעיל את MedShift עכשיו? [Y/n]" }
catch { return }
if ($answer -eq '' -or $answer -match '^[YyJj]') {
    Start-Process -FilePath $launcher -ArgumentList """$entry""" -WorkingDirectory $InstallTo
    Say "  נפתח בדפדפן..." 'Green'
}
