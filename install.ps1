<#
    MedShift installer.

    Two ways to run it:

      One line, on a machine that has nothing yet:
        irm https://raw.githubusercontent.com/MatanCH2020/medshift/main/get.ps1 | iex

      Or double-click install.bat inside a copy of the repository.

    It installs whatever is missing (Python, Git), creates an isolated
    environment, and puts a shortcut on the desktop. Nothing is installed
    system-wide except the runtimes themselves.

    Output is English on purpose. The Windows console does not apply the
    bidirectional algorithm, so Hebrew comes out visually reversed and
    unreadable. The application itself is fully Hebrew; only this terminal
    output is not.

    Kept ASCII with no byte-order mark, so the file is safe both to run
    directly and to pipe into Invoke-Expression.
#>

param(
    # Skips the "launch now?" question - for unattended installs.
    [switch]$Silent,
    # Install somewhere other than %LOCALAPPDATA%\Programs\MedShift.
    [string]$Destination
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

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
        throw "$label is missing and winget is not available on this machine. Install $label manually and run this again."
    }
    Warn "$label not found - installing automatically..."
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
Say "  MedShift installer" 'Cyan'
Say "  Shift scheduling for medical teams" 'DarkGray'
Say "  ------------------------------------------------" 'DarkGray'

# ---------------------------------------------------------------- python

Step "Checking Python"
$python = Get-Python
if (-not $python) {
    Install-With-Winget 'Python.Python.3.13' 'Python'
    $python = Get-Python
    if (-not $python) {
        throw "Python was installed but is not on PATH yet. Close this window, open a new one, and run the command again."
    }
}
Ok "Found: $python"

# ---------------------------------------------------------------- source

Step "Getting the source"
$here = if ($PSScriptRoot) { $PSScriptRoot } else { $null }
$fromRepo = $here -and (Test-Path (Join-Path $here 'pyproject.toml'))

if ($fromRepo) {
    $InstallTo = $here
    Ok "Using the local copy: $InstallTo"
} else {
    if (-not (Test-Command git)) { Install-With-Winget 'Git.Git' 'Git' }
    if (Test-Path (Join-Path $InstallTo '.git')) {
        Say "`n==> Updating the existing install at $InstallTo" 'Cyan'
        $before = (git -C $InstallTo rev-parse --short HEAD)
        # The result used to be piped to Out-Null with no exit-code check, so a
        # pull that failed - diverged history, a locally edited file, no network
        # - printed nothing and the script went on to announce success. The user
        # believed they had updated and were still on the old version. A failed
        # update has to be louder than a successful one.
        git -C $InstallTo pull --ff-only
        if ($LASTEXITCODE -ne 0) {
            Say ""
            Say "    UPDATE FAILED - you are still on version $before." 'Red'
            Say "    The files could not be updated. Most likely causes:" 'Yellow'
            Say "      - no internet connection" 'Yellow'
            Say "      - a file in the install folder was edited locally" 'Yellow'
            Say "    Nothing was changed and your data is untouched." 'Yellow'
            Say "    To force a clean update, delete this folder and run the" 'Yellow'
            Say "    installer again - your data lives elsewhere and survives:" 'Yellow'
            Say "      $InstallTo" 'DarkGray'
            throw "git pull failed with exit code $LASTEXITCODE"
        }
        $after = (git -C $InstallTo rev-parse --short HEAD)
        if ($before -eq $after) { Ok "Already up to date ($after)" }
        else { Ok "Updated $before -> $after" }
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path $InstallTo) | Out-Null
        Ok "Downloading to $InstallTo"
        git clone --depth 1 $Repo $InstallTo | Out-Null
    }
}

# ---------------------------------------------------------------- venv

Step "Preparing an isolated environment"
$venv = Join-Path $InstallTo '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
    & $python -m venv $venv
}
Ok "Ready"

Step "Installing dependencies (this can take a minute)"
& $venvPython -m pip install --quiet --upgrade pip
# Dependencies only. The application runs from this folder rather than being
# built and installed as a package, so there is no wheel build to fail on a
# machine we have never seen.
& $venvPython -m pip install --quiet -r (Join-Path $InstallTo 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw "Installing dependencies failed." }
Ok "Installed: ortools, fastapi, uvicorn, pyluach"

Step "Verifying the components load"
& $venvPython -c "import ortools.sat.python.cp_model, fastapi, uvicorn, pyluach" | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Dependencies installed but do not import. Try running the installer again." }
Ok "All components load"

# ---------------------------------------------------------------- launcher

Step "Creating the shortcut"
# Straight to pythonw.exe, the console-less interpreter. An intermediate .vbs
# launcher only adds a file that Windows Script Host refuses to run if it
# happens to carry a byte-order mark.
$launcher = Join-Path $venv 'Scripts\pythonw.exe'
$entry = Join-Path $InstallTo 'run.py'

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'),
                      (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $folder "$AppName.lnk"))
    $lnk.TargetPath       = $launcher
    $lnk.Arguments        = """$entry"""
    $lnk.WorkingDirectory = $InstallTo
    $lnk.Description      = 'MedShift - shift scheduling'
    $lnk.IconLocation     = "$launcher,0"
    $lnk.Save()
}
Ok "Shortcut created on the desktop and in the Start menu"

# ---------------------------------------------------------------- done

$dataDir = Join-Path $env:APPDATA 'MedShift'
Say ""
Say "  ------------------------------------------------" 'DarkGray'
Say "  Installation complete" 'Green'
Say ""
Say "  Start   : the 'MedShift' shortcut on your desktop" 'White'
Say "  Data    : $dataDir" 'DarkGray'
Say "  Backups : $dataDir\backups (automatic on every start)" 'DarkGray'
Say "  Log     : $dataDir\medshift.log" 'DarkGray'
Say ""
Say "  The application itself is in Hebrew. Only this installer is in" 'DarkGray'
Say "  English, because the Windows console renders Hebrew reversed." 'DarkGray'
Say ""

if ($Silent) { return }

# A host with no console to read from must not turn a finished install into an
# error on the very last line.
try { $answer = Read-Host "  Start MedShift now? [Y/n]" }
catch { return }

if ($answer -eq '' -or $answer -match '^[Yy]') {
    Start-Process -FilePath $launcher -ArgumentList """$entry""" -WorkingDirectory $InstallTo
    Say "  Opening in your browser..." 'Green'
}
