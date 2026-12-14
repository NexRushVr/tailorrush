# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Shared helpers for the importer scripts: pipeline home, active profile, projects root,
  Unity editor, downloads folder, JSON reading and Unity batch-mode plumbing.

.DESCRIPTION
  Dot-source this file. Every resolver returns an object with the chosen value and a
  human-readable Source, so the scripts (and -DryRun) can say where a setting came from.

  Resolution order (docs/dev/ARCHITECTURE.md):
    home          env AVATAR_PIPELINE_HOME > ~\.avatar-pipeline
    projects root -Root > env AVATAR_PIPELINE_PROJECTS_ROOT > active profile's unity_projects_root
    Unity editor  -UnityExe > env AVATAR_PIPELINE_UNITY_EXE > Unity Hub install of the wanted version
    downloads     -DownloadsDir > env AVATAR_PIPELINE_DOWNLOADS > ~\Downloads

  Windows PowerShell 5.1 notes that apply to everything here:
    - no ternary, no ??, no ConvertFrom-Json -AsHashtable
    - Set-StrictMode turns a missing JSON property into a terminating error; read optional
      properties through Get-JsonProperty
    - $profile and $home are automatic variables; never use them as local names
#>

Set-StrictMode -Version Latest

$script:DefaultUnityVersion = '2022.3.22f1'
$script:SentinelPrefix      = '[AVATAR_PIPELINE]'

# --- JSON ---------------------------------------------------------------------------------

function Get-JsonProperty {
    <#  StrictMode turns a missing property into a terminating error, and optional keys
        (vpmDependencies on most packages, vendor or unityVersion in a recipe) are absent all
        the time. #>
    param($Object, [Parameter(Mandatory)][string]$Name)

    if ($null -eq $Object) { return $null }
    $prop = $Object.PSObject.Properties[$Name]
    if ($prop) { $prop.Value } else { $null }
}

function Read-JsonFile {
    <#  Reads one of OUR json files (profiles, recipes, reports) as UTF-8 with or without a BOM.
        Get-Content -Raw in 5.1 decodes BOM-less UTF-8 as the ANSI code page, which mangles any
        non-ASCII character in a path. Do not use this to read-modify-write the Creator
        Companion's settings.json; see Register-VccProject in VpmLocal.ps1. #>
    param([Parameter(Mandatory)][string]$Path)

    [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8) | ConvertFrom-Json
}

function Add-JsonLine {
    <#  Appends one compact JSON object to a .jsonl file. Add-Content -Encoding utf8 writes a
        BOM when it creates the file, and a BOM in front of the first line breaks json.loads. #>
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)]$Object)

    $dir = Split-Path $Path -Parent
    if ($dir -and -not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $line = ($Object | ConvertTo-Json -Depth 8 -Compress) + "`n"
    [IO.File]::AppendAllText($Path, $line, (New-Object Text.UTF8Encoding($false)))
}

function Write-PipelineSentinel {
    <#  The console contract: "[AVATAR_PIPELINE] DONE <json>" or "[AVATAR_PIPELINE] ERROR: <message>".
        Written to the host, not the output stream, because callers collect script output. #>
    param([Parameter(Mandatory)][ValidateSet('DONE', 'ERROR')][string]$Kind, $Data)

    if ($Kind -eq 'DONE') {
        $json = if ($null -eq $Data) { '{}' } else { $Data | ConvertTo-Json -Depth 6 -Compress }
        Write-Host ("{0} DONE {1}" -f $script:SentinelPrefix, $json)
    } else {
        Write-Host ("{0} ERROR: {1}" -f $script:SentinelPrefix, $Data)
    }
}

# --- pipeline home and profile --------------------------------------------------------------

function Get-PipelineHome {
    if ($env:AVATAR_PIPELINE_HOME) { return $env:AVATAR_PIPELINE_HOME }
    Join-Path $HOME '.avatar-pipeline'
}

function Get-ActiveProfile {
    <#  Reads <home>\active_profile and <home>\profiles\<Name>.json. Never throws: when there is
        no usable profile, Data is $null and Problem says why. #>
    $homeDir = Get-PipelineHome
    $result = [pscustomobject]@{ Home = $homeDir; Name = $null; Path = $null; Data = $null; Problem = $null }

    $pointer = Join-Path $homeDir 'active_profile'
    if (-not (Test-Path -LiteralPath $pointer -PathType Leaf)) {
        $result.Problem = "no active profile ($pointer does not exist)"
        return $result
    }
    $name = ([IO.File]::ReadAllText($pointer, [Text.Encoding]::UTF8)).Trim()
    if ($name -match '\.json$') { $name = $name.Substring(0, $name.Length - 5) }
    if (-not $name) {
        $result.Problem = "$pointer is empty"
        return $result
    }
    $result.Name = $name
    $result.Path = Join-Path $homeDir "profiles\$name.json"
    if (-not (Test-Path -LiteralPath $result.Path -PathType Leaf)) {
        $result.Problem = "active profile '$name' has no file at $($result.Path)"
        return $result
    }
    try {
        $result.Data = Read-JsonFile $result.Path
    } catch {
        $result.Problem = "profile $($result.Path) is not valid JSON: $($_.Exception.Message)"
    }
    $result
}

# --- settings resolution ------------------------------------------------------------------

function Resolve-ProjectsRoot {
    <#  -Root > env AVATAR_PIPELINE_PROJECTS_ROOT > active profile's unity_projects_root > error. #>
    param([string]$Explicit)

    if ($Explicit) {
        return [pscustomobject]@{ Path = $Explicit; Source = '-Root parameter' }
    }
    if ($env:AVATAR_PIPELINE_PROJECTS_ROOT) {
        return [pscustomobject]@{ Path = $env:AVATAR_PIPELINE_PROJECTS_ROOT; Source = 'env AVATAR_PIPELINE_PROJECTS_ROOT' }
    }
    $active = Get-ActiveProfile
    if ($active.Data) {
        $root = [string](Get-JsonProperty $active.Data 'unity_projects_root')
        if ($root) {
            return [pscustomobject]@{ Path = $root; Source = "profile '$($active.Name)' unity_projects_root" }
        }
        $why = "profile '$($active.Name)' has an empty unity_projects_root"
    } else {
        $why = $active.Problem
    }
    throw ("No Unity projects root. Pass -Root <folder>, set AVATAR_PIPELINE_PROJECTS_ROOT, or set " +
           "unity_projects_root in the active profile. Profile lookup: $why.")
}

function Resolve-DownloadsDir {
    <#  -DownloadsDir > env AVATAR_PIPELINE_DOWNLOADS > ~\Downloads. Relative .unitypackage paths
        in a recipe are resolved against this folder. #>
    param([string]$Explicit)

    if ($Explicit) {
        return [pscustomobject]@{ Path = $Explicit; Source = '-DownloadsDir parameter' }
    }
    if ($env:AVATAR_PIPELINE_DOWNLOADS) {
        return [pscustomobject]@{ Path = $env:AVATAR_PIPELINE_DOWNLOADS; Source = 'env AVATAR_PIPELINE_DOWNLOADS' }
    }
    [pscustomobject]@{ Path = (Join-Path $HOME 'Downloads'); Source = 'default ~\Downloads' }
}

function Resolve-PackageFile {
    <#  A recipe's .unitypackage entry is either absolute or relative to the downloads folder. #>
    param([Parameter(Mandatory)][string]$Path, [Parameter(Mandatory)][string]$DownloadsDir)

    if ([IO.Path]::IsPathRooted($Path)) { return $Path }
    Join-Path $DownloadsDir $Path
}

function Get-ProjectEditorVersion {
    <#  m_EditorVersion from <project>\ProjectSettings\ProjectVersion.txt, or $null. Works for the
        VCC template folder too, which carries the same file. #>
    param([Parameter(Mandatory)][string]$ProjectPath)

    $pv = Join-Path $ProjectPath 'ProjectSettings\ProjectVersion.txt'
    if (-not (Test-Path -LiteralPath $pv -PathType Leaf)) { return $null }
    foreach ($line in [IO.File]::ReadAllLines($pv)) {
        if ($line -match '^m_EditorVersion:\s*(\S+)') { return $matches[1] }
    }
    $null
}

function Get-UnityExeVersion {
    <#  Unity.exe's ProductVersion is "2022.3.22f1_887be4894c44"; the part before '_' is the editor version. #>
    param([Parameter(Mandatory)][string]$Path)

    try { $v = (Get-Item -LiteralPath $Path).VersionInfo.ProductVersion } catch { return $null }
    if ($v) { ($v -split '_')[0] } else { $null }
}

function Get-UnityHubEditorRoots {
    <#  Folders Unity Hub installs editors into: the default Program Files location plus the
        custom location from Hub > Preferences > Installs, when one is set. #>
    $roots = New-Object System.Collections.Generic.List[string]
    foreach ($pf in @($env:ProgramW6432, $env:ProgramFiles)) {
        if (-not $pf) { continue }
        $d = Join-Path $pf 'Unity\Hub\Editor'
        if (-not $roots.Contains($d)) { $roots.Add($d) }
    }
    if ($env:APPDATA) {
        $secondary = Join-Path $env:APPDATA 'UnityHub\secondaryInstallPath.json'
        if (Test-Path -LiteralPath $secondary -PathType Leaf) {
            try {
                $custom = [string](Read-JsonFile $secondary)
                if ($custom -and -not $roots.Contains($custom)) { $roots.Add($custom) }
            } catch { }
        }
    }
    $roots.ToArray()
}

function Resolve-UnityExe {
    <#  -UnityExe > env AVATAR_PIPELINE_UNITY_EXE > Unity Hub install of $Version > error.
        An explicit editor of a different version is allowed but warned about: opening a project
        with another editor upgrades (or refuses) it. #>
    param([string]$Explicit, [string]$Version = $script:DefaultUnityVersion)

    $pick = $null
    if ($Explicit) {
        $pick = [pscustomobject]@{ Path = $Explicit; Source = '-UnityExe parameter' }
    } elseif ($env:AVATAR_PIPELINE_UNITY_EXE) {
        $pick = [pscustomobject]@{ Path = $env:AVATAR_PIPELINE_UNITY_EXE; Source = 'env AVATAR_PIPELINE_UNITY_EXE' }
    }
    if ($pick) {
        if (-not (Test-Path -LiteralPath $pick.Path -PathType Leaf)) {
            throw "Unity editor from $($pick.Source) does not exist: $($pick.Path)"
        }
        $found = Get-UnityExeVersion $pick.Path
        if ($found -and $Version -and $found -ne $Version) {
            Write-Warning "Unity $found ($($pick.Source)) is not the wanted $Version; the project may be upgraded or refuse to open."
        }
        return $pick
    }

    $checked = @()
    foreach ($editorRoot in (Get-UnityHubEditorRoots)) {
        $exe = Join-Path $editorRoot "$Version\Editor\Unity.exe"
        $checked += $exe
        if (Test-Path -LiteralPath $exe -PathType Leaf) {
            return [pscustomobject]@{ Path = $exe; Source = "Unity Hub install of $Version" }
        }
    }
    throw ("Unity $Version is not installed where Unity Hub puts editors (checked: $($checked -join '; ')). " +
           "Install $Version from Unity Hub (Installs > Install Editor > Archive), or pass -UnityExe <path to Unity.exe> " +
           "or set AVATAR_PIPELINE_UNITY_EXE.")
}

# --- Unity batch mode ---------------------------------------------------------------------

function Get-ImportedAssetCount {
    <#  Number of "Start importing Assets/..." lines after Unity's "Import package from" line in
        an -importPackage log. A package Unity cannot read is skipped without an error: exit 0,
        no compile errors, nothing imported. Zero also happens when every asset in the package
        is already in the project unchanged, so treat it as a warning, not a failure.
        Assets already present with the same GUID are logged under their existing path (often
        Packages/...), so they don't count here either. #>
    param([Parameter(Mandatory)][string]$LogPath)

    if (-not (Test-Path -LiteralPath $LogPath -PathType Leaf)) { return 0 }
    $started = $false
    $count = 0
    foreach ($line in [IO.File]::ReadLines($LogPath, [Text.Encoding]::UTF8)) {
        if (-not $started) {
            if ($line.StartsWith('Import package from')) { $started = $true }
            continue
        }
        if ($line.StartsWith('Start importing Assets/')) { $count++ }
    }
    $count
}

function Resolve-PythonExe {
    <#  The Python that runs the importer's helper scripts (strip_unitypackage.py). The first
        `python` or `python3` on PATH that actually runs: the Microsoft Store alias for python.exe
        exists on PATH on many machines and only opens the Store. Returns Path + Version or
        throws. #>
    foreach ($name in 'python', 'python3') {
        $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $cmd) { continue }
        $old = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try {
            $ver = & $cmd.Source -c "import sys; print('%d.%d' % sys.version_info[:2])"
            $code = $LASTEXITCODE
        } catch {
            $code = 1
        } finally {
            $ErrorActionPreference = $old
        }
        if ($code -eq 0 -and $ver -match '^3\.(\d+)') {
            if ([int]$matches[1] -lt 8) { continue }
            return [pscustomobject]@{ Path = $cmd.Source; Version = [string]$ver }
        }
    }
    throw 'Python 3.8 or newer was not found on PATH (python or python3). Install Python 3.10+ from python.org and re-run.'
}

function Test-UnityProjectOpen {
    <#  Two editors on one project corrupt the Library, and a batch run against an open project
        fails. An open editor holds Temp\UnityLockfile exclusively; if the file exists but can be
        opened with no sharing, the editor that wrote it is gone (stale lock). #>
    param([Parameter(Mandatory)][string]$ProjectPath)

    $lock = Join-Path $ProjectPath 'Temp\UnityLockfile'
    if (-not (Test-Path -LiteralPath $lock)) { return $false }
    try {
        $fs = [IO.File]::Open($lock, 'Open', 'ReadWrite', 'None')
        $fs.Close()
        return $false
    } catch {
        return $true
    }
}

function ConvertTo-CommandLine {
    <#  Start-Process -ArgumentList joins an array with plain spaces and quotes nothing, so any
        path containing a space arrives at Unity split into pieces. Building the command line
        by hand and quoting every argument is the only way to pass one reliably.
        Standard Windows rules: backslashes are literal unless they precede a quote, so double
        the ones in front of an embedded quote and at the very end ("D:\Projects\" would
        otherwise escape its own closing quote). #>
    param([string[]]$Arguments)

    ($Arguments | ForEach-Object {
        if ($_ -match '[\s"]') {
            $escaped = $_ -replace '(\\*)"', '$1$1\"'
            $escaped = $escaped -replace '(\\+)$', '$1$1'
            '"' + $escaped + '"'
        } else { $_ }
    }) -join ' '
}
