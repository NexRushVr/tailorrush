# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  End-to-end: recipe JSON -> Unity project with a purchased avatar imported and verified.

.DESCRIPTION
  1. scaffold  VCC Avatar template + offline VPM packages + VCC/ALCOM registration + local-only git
  2. verifier  copies tools\unity\Editor\Importer\AvatarImportReport.cs to Assets\Editor\AvatarPipeline\Importer\
  2b. strip    unityPackages entries with excludePrefixes/relocate are rewritten by strip_unitypackage.py
               into <project>\VendorPackages\<name> (stripped).unitypackage, which is imported instead
  3. import    one blocking Unity batch run per .unitypackage, after a warm-up run
  4. verify    batch run of AvatarPipeline.AvatarImportReport.Run -> Logs\import\avatar-import-report.json
  5. commit    snapshot of the imported state in the project's local git repo
  6. log       one JSON line appended to <home>\imports.jsonl

  Every input is checked before anything is written, so a missing download or an uncached
  package stops the run before a half-built project exists. -DryRun prints that plan and exits
  without writing anything or launching Unity.

  -Recipe is a path, or a bare name looked up as <home>\recipes\<name>.json.
  Settings resolution is described in ImporterCommon.ps1 (-Root / -UnityExe / -DownloadsDir,
  the AVATAR_PIPELINE_* environment variables, the active profile).

  The last line is "[AVATAR_PIPELINE] DONE <json>" (exit 0) or "[AVATAR_PIPELINE] ERROR: <message>" (exit 1).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Invoke-AvatarImport.ps1 -Recipe ExampleAvatar -DryRun
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Invoke-AvatarImport.ps1 -Recipe ExampleAvatar
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Invoke-AvatarImport.ps1 -Recipe D:\Recipes\ExampleAvatar.json -SkipImport   # scaffold only
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Recipe,
    [string]$Root,
    [string]$UnityExe,
    [string]$DownloadsDir,
    [string]$TemplatePath,
    [int]$TimeoutMinutes = 60,
    [switch]$SkipImport,
    [switch]$SkipReport,
    [switch]$SkipWarmup,
    [switch]$NoGit,
    [switch]$NoRegister,
    [switch]$Force,
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'VpmLocal.ps1')

$ImporterDir  = Split-Path $PSScriptRoot -Parent
$ToolsDir     = Split-Path $ImporterDir -Parent
$StripScript  = Join-Path $PSScriptRoot 'strip_unitypackage.py'
$VerifierFile = Join-Path $ToolsDir 'unity\Editor\Importer\AvatarImportReport.cs'
$VerifierDest = 'Assets\Editor\AvatarPipeline\Importer'
$ReportMethod = 'AvatarPipeline.AvatarImportReport.Run'
$GitScript    = Join-Path $ToolsDir 'backup\Initialize-ProjectGit.ps1'
$HomeDir      = Get-PipelineHome
$RunLog       = Join-Path $HomeDir 'imports.jsonl'

# --- helpers --------------------------------------------------------------------------

$problems = New-Object System.Collections.Generic.List[string]

function Write-Plan([string]$Label, [string]$Value, [string]$Source) {
    $line = '  {0,-14}: {1}' -f $Label, $Value
    if ($Source) { $line += "   ($Source)" }
    Write-Host $line
}

function Add-Problem([string]$Message) {
    $problems.Add($Message)
    Write-Host "    ! $Message" -ForegroundColor Red
}

function Resolve-RecipePath([string]$Value) {
    $candidates = @($Value)
    if (-not [IO.Path]::IsPathRooted($Value)) {
        $recipesDir = Join-Path $HomeDir 'recipes'
        $candidates += (Join-Path $recipesDir $Value)
        if ($Value -notmatch '\.json$') { $candidates += (Join-Path $recipesDir "$Value.json") }
    }
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c -PathType Leaf) { return (Resolve-Path -LiteralPath $c).ProviderPath }
    }
    throw "Recipe '$Value' not found. Checked: $($candidates -join '; ')"
}

function Invoke-GitRead([string]$Repo, [string[]]$GitArgs) {
    # stderr is deliberately not redirected: in Windows PowerShell 5.1 that turns each line into
    # an error record, which aborts a script running with ErrorActionPreference=Stop.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = & git -C $Repo @GitArgs } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -eq 0 -and $null -ne $out) { $out }
}

function ConvertTo-PackageEntry($Entry) {
    <#  A unityPackages entry is a path string, or an object
          { "path": "...", "excludePrefixes": ["Assets/_PoiyomiShaders"], "relocate": { "old": "new" } }
        Returns Path, ExcludePrefixes (array), Relocate (array of "old=new") and Unknown keys. #>
    if ($Entry -is [string]) {
        return [pscustomobject]@{ Path = $Entry; ExcludePrefixes = @(); Relocate = @(); Unknown = @() }
    }
    $known = @('path', 'excludePrefixes', 'relocate')
    $unknown = @($Entry.PSObject.Properties | Where-Object { $known -notcontains $_.Name } | ForEach-Object { $_.Name })
    $prefixes = @(Get-JsonProperty $Entry 'excludePrefixes' | Where-Object { $_ } | ForEach-Object { [string]$_ })
    $relocate = @()
    $relObj = Get-JsonProperty $Entry 'relocate'
    if ($relObj) {
        foreach ($p in $relObj.PSObject.Properties) { $relocate += ('{0}={1}' -f $p.Name, [string]$p.Value) }
    }
    [pscustomobject]@{
        Path            = [string](Get-JsonProperty $Entry 'path')
        ExcludePrefixes = $prefixes
        Relocate        = $relocate
        Unknown         = $unknown
    }
}

function Invoke-StripPackage([string]$Python, $Item) {
    <#  Runs strip_unitypackage.py for one plan item; returns a summary for the run log. #>
    Write-Host "=== Strip: $(Split-Path $Item.Source -Leaf)" -ForegroundColor Cyan
    $stripArgs = @('-I', $StripScript, '--in', $Item.Source, '--out', $Item.Import)
    foreach ($p in $Item.ExcludePrefixes) { $stripArgs += @('--exclude-prefix', $p) }
    foreach ($rl in $Item.Relocate)       { $stripArgs += @('--relocate', $rl) }

    # stderr is deliberately not redirected (Windows PowerShell 5.1 would turn each line into an
    # error record). The script reports through its own sentinel on stdout.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $lines = @(& $Python @stripArgs) } finally { $ErrorActionPreference = $old }
    $code = $LASTEXITCODE

    $donePrefix  = "$script:SentinelPrefix DONE "
    $errorPrefix = "$script:SentinelPrefix ERROR: "
    $done = $null
    foreach ($line in $lines) {
        $text = [string]$line
        if ($text.StartsWith($donePrefix))  { $done = $text.Substring($donePrefix.Length) | ConvertFrom-Json; continue }
        if ($text.StartsWith($errorPrefix)) { throw "strip_unitypackage.py: $($text.Substring($errorPrefix.Length)) ($($Item.Source))" }
        Write-Host "  $text"
    }
    if ($code -ne 0 -or $null -eq $done) { throw "strip_unitypackage.py failed (exit $code) for $($Item.Source)" }
    if ($done.dropped_still_referenced -gt 0) {
        Write-Warning ("  $($done.dropped_still_referenced) stripped GUID(s) are still referenced by kept assets " +
                       "(listed above). The package you install instead must provide each one at the same " +
                       "GUID, or those references break; add a relocate entry for any it lacks.")
    }
    [pscustomobject]@{
        Source          = $Item.Source
        Output          = $Item.Import
        Dropped         = $done.dropped
        AssetsOut       = $done.assets_out
        Relocated       = $done.relocated
        StillReferenced = $done.dropped_still_referenced
    }
}

function Invoke-ImportReport([string]$ProjectPath, [string]$Exe, [string]$ReportPath, [int]$Minutes) {
    Write-Host "=== Verification pass" -ForegroundColor Cyan
    $logDir = Split-Path $ReportPath -Parent
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    if (Test-Path -LiteralPath $ReportPath) { Remove-Item -LiteralPath $ReportPath -Force }

    foreach ($attempt in 1, 2) {
        $logName = if ($attempt -eq 1) { '99-report.log' } else { '99-report-retry.log' }
        $log = Join-Path $logDir $logName
        $reportArgs = @('-batchmode', '-nographics', '-quit', '-silent-crashes',
                        '-projectPath', $ProjectPath, '-logFile', $log,
                        '-executeMethod', $ReportMethod, '-reportPath', $ReportPath)
        $proc = Start-Process -FilePath $Exe -ArgumentList (ConvertTo-CommandLine $reportArgs) -PassThru -WindowStyle Hidden
        $null = $proc.Handle
        if (-not $proc.WaitForExit($Minutes * 60 * 1000)) {
            try { $proc.Kill() } catch {}
            throw "Verification pass timed out after $Minutes minutes. Log: $log"
        }

        # Batch-mode stdout is empty; success is the DONE marker in the log, not the exit code.
        $logText = ''
        if (Test-Path -LiteralPath $log) { $logText = [IO.File]::ReadAllText($log, [Text.Encoding]::UTF8) }
        if ($logText -match '\[AVATAR_PIPELINE\] DONE ' -and (Test-Path -LiteralPath $ReportPath)) {
            return (Read-JsonFile $ReportPath)
        }
        $err = [regex]::Match($logText, '\[AVATAR_PIPELINE\] ERROR: (.*)')
        if ($err.Success) { throw "Verification pass failed: $($err.Groups[1].Value.Trim()). Log: $log" }

        # The first compile after new editor scripts land can run before they are part of the
        # assembly, so the entry point is "not found". The second run sees it.
        if ($attempt -eq 1 -and $logText -match 'executeMethod (class|method) .* could not be found') {
            Write-Warning "  report entry point not found on the first compile; retrying once"
            continue
        }
        throw "Verification pass did not finish (exit $($proc.ExitCode), no DONE marker). Log: $log"
    }
}

# --- main -----------------------------------------------------------------------------

$started     = $false
$name        = $null
$recipePath  = $null
$projectPath = $null

try {
    # --- recipe ---------------------------------------------------------------------
    $recipePath = Resolve-RecipePath $Recipe
    $r = Read-JsonFile $recipePath

    $name = [string](Get-JsonProperty $r 'name')
    if (-not $name) { throw "Recipe $recipePath has no 'name'." }
    if ($name -match '[\\/:*?"<>|]' -or $name -ne $name.Trim() -or $name.EndsWith('.')) {
        throw "Recipe name '$name' is not a valid folder name."
    }
    $displayName = [string](Get-JsonProperty $r 'displayName')
    if (-not $displayName) { $displayName = $name }
    $vendor             = [string](Get-JsonProperty $r 'vendor')
    $recipeUnityVersion = [string](Get-JsonProperty $r 'unityVersion')

    $packages = @{}
    $pkgObj = Get-JsonProperty $r 'packages'
    if ($pkgObj) { foreach ($p in $pkgObj.PSObject.Properties) { $packages[$p.Name] = [string]$p.Value } }
    $packageFolders = @{}
    $pfObj = Get-JsonProperty $r 'packageFolders'
    if ($pfObj) { foreach ($p in $pfObj.PSObject.Properties) { $packageFolders[$p.Name] = [string]$p.Value } }
    $unityPackagesRaw = @(Get-JsonProperty $r 'unityPackages' | Where-Object { $_ })

    Write-Host ""
    Write-Host "########  $displayName" -ForegroundColor Magenta
    if ($DryRun) { Write-Host "  (dry run: nothing is written and Unity is not launched)" -ForegroundColor Yellow }
    Write-Plan 'recipe' $recipePath
    Write-Plan 'pipeline home' $HomeDir

    # --- projects root and project --------------------------------------------------
    $rootInfo = $null
    try {
        $rootInfo = Resolve-ProjectsRoot -Explicit $Root
    } catch {
        Write-Plan 'projects root' '(unresolved)'
        Add-Problem $_.Exception.Message
    }
    $projectExists = $false
    if ($rootInfo) {
        Write-Plan 'projects root' $rootInfo.Path $rootInfo.Source
        if (-not (Test-Path -LiteralPath $rootInfo.Path -PathType Container)) {
            Add-Problem "projects root '$($rootInfo.Path)' does not exist; create the folder first"
        }
        $projectPath   = Join-Path $rootInfo.Path $name
        $projectExists = Test-Path -LiteralPath $projectPath
        if (-not $projectExists) {
            Write-Plan 'project' $projectPath 'new'
        } elseif ($Force) {
            Write-Plan 'project' $projectPath 'exists; reused because of -Force'
            if (Test-UnityProjectOpen $projectPath) { Add-Problem "Unity has '$projectPath' open; close it first" }
        } else {
            Write-Plan 'project' $projectPath 'exists'
            Add-Problem "'$projectPath' already exists; pass -Force to reuse it"
        }
    }

    # --- template and editor version ------------------------------------------------
    $template = $null
    if ($rootInfo -and -not $projectExists) {
        try {
            $template = Resolve-VccTemplate -Explicit $TemplatePath
            Write-Plan 'template' $template.Path $template.Source
        } catch {
            Write-Plan 'template' '(not found)'
            Add-Problem $_.Exception.Message
        }
    }

    $baseVersion = $null
    if ($projectExists) { $baseVersion = Get-ProjectEditorVersion $projectPath }
    elseif ($template)  { $baseVersion = Get-ProjectEditorVersion $template.Path }

    $unityVersion  = $script:DefaultUnityVersion
    $versionSource = 'default'
    if ($recipeUnityVersion) { $unityVersion = $recipeUnityVersion; $versionSource = 'recipe unityVersion' }
    elseif ($baseVersion)    { $unityVersion = $baseVersion; $versionSource = $(if ($projectExists) { 'existing project' } else { 'template ProjectVersion.txt' }) }
    Write-Plan 'unity version' $unityVersion $versionSource
    if ($recipeUnityVersion -and $baseVersion -and $baseVersion -ne $recipeUnityVersion) {
        Write-Warning "the recipe wants Unity $recipeUnityVersion but the project/template says $baseVersion; Unity upgrades the project when it opens it"
    }

    $needUnity = -not ($SkipImport -and $SkipReport)
    $unity = $null
    try {
        $unity = Resolve-UnityExe -Explicit $UnityExe -Version $unityVersion
        Write-Plan 'unity editor' $unity.Path $unity.Source
    } catch {
        if ($needUnity) {
            Write-Plan 'unity editor' '(not found)'
            Add-Problem $_.Exception.Message
        } else {
            Write-Plan 'unity editor' '(not needed with -SkipImport -SkipReport)'
        }
    }

    # --- inputs ---------------------------------------------------------------------
    $downloads = Resolve-DownloadsDir -Explicit $DownloadsDir
    Write-Plan 'downloads' $downloads.Path $downloads.Source

    # One plan item per unityPackages entry: Source is the download, Import is what Unity gets
    # (the same file, or the stripped copy written in step 2b).
    $importPlan = @()
    $strippedNames = @{}
    if ($unityPackagesRaw.Count -eq 0) {
        Write-Plan 'unitypackages' '(none listed)'
    } else {
        Write-Host '  unitypackages :'
        $n = 0
        foreach ($raw in $unityPackagesRaw) {
            $n++
            $entry = ConvertTo-PackageEntry $raw
            if (-not $entry.Path) {
                Add-Problem "unityPackages entry $n has no 'path'"
                continue
            }
            $full = Resolve-PackageFile -Path $entry.Path -DownloadsDir $downloads.Path
            if (Test-Path -LiteralPath $full -PathType Leaf) {
                Write-Host ('    {0}. {1}  ({2:N1} MB)' -f $n, $full, ((Get-Item -LiteralPath $full).Length / 1MB))
            } elseif ($SkipImport) {
                Write-Host ('    {0}. {1}  (missing; ignored with -SkipImport)' -f $n, $full) -ForegroundColor Yellow
            } else {
                Write-Host ('    {0}. {1}' -f $n, $full)
                Add-Problem "unitypackage not found: $full"
            }
            foreach ($k in $entry.Unknown) {
                Add-Problem "unityPackages entry $n has an unknown key '$k' (expected path, excludePrefixes, relocate)"
            }
            $item = [pscustomobject]@{
                Source          = $full
                Import          = $full
                Stem            = [IO.Path]::GetFileNameWithoutExtension($full)
                ExcludePrefixes = $entry.ExcludePrefixes
                Relocate        = $entry.Relocate
                Strip           = (($entry.ExcludePrefixes.Count + $entry.Relocate.Count) -gt 0)
            }
            if ($item.Strip) {
                $outName = '{0} (stripped).unitypackage' -f $item.Stem
                $where = '<project>'
                if ($projectPath) { $where = $projectPath }
                if ($entry.ExcludePrefixes.Count) { Write-Host ('       strip   : {0}' -f ($entry.ExcludePrefixes -join ', ')) }
                foreach ($rl in $entry.Relocate) {
                    $from, $to = $rl -split '=', 2
                    Write-Host ('       move    : {0} -> {1}' -f $from, $to)
                }
                Write-Host ('       imports : {0}' -f (Join-Path $where "VendorPackages\$outName"))
                if ($strippedNames.ContainsKey($outName)) {
                    Add-Problem "two stripped unityPackages entries would both write '$outName'; rename one download"
                }
                $strippedNames[$outName] = $true
            }
            $importPlan += $item
        }
    }
    $unityPackages = @($importPlan | ForEach-Object { $_.Import })

    # The strip step runs Python; check it now rather than after the scaffold exists.
    $python = $null
    if ($strippedNames.Count -gt 0 -and -not $SkipImport) {
        try {
            $python = Resolve-PythonExe
            Write-Plan 'python' ('{0} ({1})' -f $python.Path, $python.Version) 'runs strip_unitypackage.py'
        } catch {
            Write-Plan 'python' '(not found)'
            Add-Problem $_.Exception.Message
        }
    }

    if ($packages.Count -eq 0 -and $packageFolders.Count -eq 0) {
        Write-Plan 'vpm packages' "(none; VCC/ALCOM resolves the template's own vpm-manifest.json later)"
    } else {
        Write-Host '  vpm packages  :'
        foreach ($id in ($packages.Keys | Sort-Object)) {
            if ($packageFolders.ContainsKey($id)) { continue }   # listed below, copied from a folder
            try {
                $hit = Resolve-VpmPackage -PackageId $id -Version $packages[$id]
                Write-Host ('    + {0,-44} {1,-14} {2}' -f $id, $hit.Version, (Split-Path $hit.Path -Leaf))
            } catch {
                Write-Host ('    ! {0,-44} {1}' -f $id, $packages[$id]) -ForegroundColor Red
                Add-Problem $_.Exception.Message
            }
        }
        foreach ($id in ($packageFolders.Keys | Sort-Object)) {
            $folder = $packageFolders[$id]
            try {
                if (-not [IO.Path]::IsPathRooted($folder)) { throw "packageFolders path for '$id' must be absolute: $folder" }
                if (-not (Test-Path -LiteralPath $folder -PathType Container)) { throw "packageFolders path for '$id' not found: $folder" }
                if ($projectPath -and ([IO.Path]::GetFullPath($folder) + '\').StartsWith(
                        ([IO.Path]::GetFullPath($projectPath).TrimEnd('\') + '\'), [StringComparison]::OrdinalIgnoreCase)) {
                    throw "packageFolders path for '$id' is inside the project being built; choose a permitted folder from another of your own licensed projects: $folder"
                }
                $pm = Get-FolderPackageManifest -Folder $folder
                $pmName = [string](Get-JsonProperty $pm 'name')
                if ($pmName -ne $id) { throw "packageFolders path for '$id' holds package '$pmName': $folder" }
                Write-Host ('    + {0,-44} {1,-14} copied from {2}' -f $id, (Get-JsonProperty $pm 'version'), $folder)
            } catch {
                Write-Host ('    ! {0,-44} {1}' -f $id, $folder) -ForegroundColor Red
                Add-Problem $_.Exception.Message
            }
        }
        if (-not $packages.ContainsKey('com.vrchat.avatars') -and -not $packageFolders.ContainsKey('com.vrchat.avatars')) {
            Write-Warning "the recipe does not list com.vrchat.avatars; the written vpm-manifest.json replaces the template's, so the avatar SDK would be missing"
        }
    }

    # --- side effects that will happen ----------------------------------------------
    if ($NoRegister) {
        Write-Plan 'VCC/ALCOM' 'skipped (-NoRegister)'
    } elseif ($projectPath) {
        $reg  = Register-VccProject -ProjectPath $projectPath -WhatIfOnly
        $apps = @(Get-VccRunningApps)
        $regText = switch ($reg) {
            'would-register'     { 'registers the project in settings.json (backup first, text splice)' }
            'already-registered' { 'already registered' }
            default              { "cannot register automatically ($reg); add it from the app's Projects page" }
        }
        if ($reg -eq 'would-register' -and $apps.Count -gt 0) {
            $regText += "; $($apps -join ', ') is running, close it first or registration is skipped"
        }
        Write-Plan 'VCC/ALCOM' $regText
    }

    if ($NoGit) {
        Write-Plan 'git' 'skipped (-NoGit)'
    } elseif (-not (Get-Command git -ErrorAction SilentlyContinue)) {
        Write-Plan 'git' '(git not found)'
        Add-Problem 'git is not on PATH; install Git for Windows or pass -NoGit'
    } elseif (-not (Test-Path -LiteralPath $GitScript -PathType Leaf)) {
        Write-Plan 'git' '(backup script missing)'
        Add-Problem "missing $GitScript; pass -NoGit"
    } elseif ($projectExists -and (Test-Path -LiteralPath (Join-Path $projectPath '.git'))) {
        $remotes = @(Invoke-GitRead $projectPath @('remote'))
        if ($remotes.Count -gt 0) {
            Write-Plan 'git' "existing repo has remote(s) $($remotes -join ', '); commits will be refused (local-only policy)"
        } else {
            Write-Plan 'git' 'existing local-only repo; commits the scaffold and the imported state'
        }
    } else {
        Write-Plan 'git' 'new local-only repo; commits the scaffold and the imported state'
    }
    Write-Plan 'run log' $RunLog

    if ($problems.Count -gt 0) {
        Write-Host ""
        Write-Host "$($problems.Count) problem(s) to fix before importing:" -ForegroundColor Red
        foreach ($p in $problems) { Write-Host "  - $p" -ForegroundColor Red }
        if ($DryRun) {
            Write-PipelineSentinel ERROR "dry run found $($problems.Count) problem(s)"
            exit 1
        }
        throw "preflight found $($problems.Count) problem(s); nothing was changed"
    }

    if ($DryRun) {
        Write-Host ""
        Write-Host "Dry run OK: nothing was written and Unity was not launched." -ForegroundColor Green
        $unityPath = $null
        if ($unity) { $unityPath = $unity.Path }
        Write-PipelineSentinel DONE ([ordered]@{
            dryRun        = $true
            project       = $projectPath
            projectsRoot  = $rootInfo.Path
            rootSource    = $rootInfo.Source
            unityExe      = $unityPath
            unityVersion  = $unityVersion
            vpmPackages   = @(@($packages.Keys) + @($packageFolders.Keys) | Sort-Object -Unique).Count
            unityPackages = $unityPackages.Count
            stripped      = $strippedNames.Count
        })
        exit 0
    }

    # --- 1. scaffold ----------------------------------------------------------------
    $started = $true
    $clock = [Diagnostics.Stopwatch]::StartNew()
    $templateArg = ''
    if ($template) { $templateArg = $template.Path }
    $projectPath = & (Join-Path $PSScriptRoot 'New-AvatarProject.ps1') `
        -Name $name -Root $rootInfo.Path -Packages $packages -PackageFolders $packageFolders `
        -TemplatePath $templateArg -NoGit:$NoGit -NoRegister:$NoRegister -Force:$Force | Select-Object -Last 1

    # --- 2. drop in the batch-mode verifier -----------------------------------------
    $editorDir = Join-Path $projectPath $VerifierDest
    New-Item -ItemType Directory -Force -Path $editorDir | Out-Null
    Copy-Item -LiteralPath $VerifierFile -Destination $editorDir -Force

    # --- 2b. strip bundled folders --------------------------------------------------
    # The stripped copy lives in the project's VendorPackages\ folder: outside Assets\ (Unity
    # ignores it), and the project's .gitignore excludes *.unitypackage, so it is never committed.
    $strippedRuns = @()
    if (-not $SkipImport) {
        foreach ($item in $importPlan) {
            if (-not $item.Strip) { continue }
            $item.Import = Join-Path $projectPath ('VendorPackages\{0} (stripped).unitypackage' -f $item.Stem)
            $strippedRuns += Invoke-StripPackage -Python $python.Path -Item $item
        }
    }
    $unityPackages = @($importPlan | ForEach-Object { $_.Import })

    # --- 3. import ------------------------------------------------------------------
    $importResults = @()
    if (-not $SkipImport -and $unityPackages.Count -gt 0) {
        $importResults = @(& (Join-Path $PSScriptRoot 'Import-UnityPackages.ps1') `
            -ProjectPath $projectPath -PackagePaths $unityPackages `
            -UnityExe $unity.Path -TimeoutMinutes $TimeoutMinutes -SkipWarmup:$SkipWarmup)
    }

    # --- 4. verify ------------------------------------------------------------------
    $reportPath = Join-Path $projectPath 'Logs\import\avatar-import-report.json'
    $report = $null
    $avatarCount = 0
    $warningCount = 0
    if (-not $SkipReport) {
        $report = Invoke-ImportReport -ProjectPath $projectPath -Exe $unity.Path -ReportPath $reportPath -Minutes $TimeoutMinutes
        $avatars  = @(Get-JsonProperty $report 'avatars')
        $warnings = @(Get-JsonProperty $report 'warnings')
        $avatarCount  = $avatars.Count
        $warningCount = $warnings.Count
        Write-Host ("  scenes: {0}  avatars: {1}  assets: {2}" -f @(Get-JsonProperty $report 'scenes').Count, $avatarCount, (Get-JsonProperty $report 'totalAssets')) -ForegroundColor Green
        foreach ($a in $avatars) {
            # Parameter bits are informational: VRCFury compresses parameters at build time, so
            # a count above 256 is not an upload blocker on its own.
            Write-Host ("  - {0,-24} {1,7:N0} tris  {2,2} SMR  {3,3} bones  {4,2} PB  {5,4} param bits  [{6}]" -f `
                $a.name, $a.triangles, $a.skinnedMeshRenderers, $a.bones, $a.physBones,
                $a.expressionParameterCost, (Split-Path $a.scene -Leaf))
        }
        foreach ($w in $warnings) { Write-Warning "  $w" }
    }

    # --- 5. commit the imported state -----------------------------------------------
    $commit = $null
    if (-not $NoGit) {
        $message = "Import: $displayName"
        if ($SkipImport -or $unityPackages.Count -eq 0) { $message = "Add import verifier: $displayName (no unitypackage imported)" }
        & $GitScript -Path $projectPath -Message $message -NoSentinel | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "  git: the imported state was not committed (see the messages above)."
        } else {
            $commit = [string](Invoke-GitRead $projectPath @('rev-parse', '--short', 'HEAD') | Select-Object -First 1)
        }
    }

    # --- 6. log the run -------------------------------------------------------------
    $clock.Stop()
    $reportFile = $null
    if (Test-Path -LiteralPath $reportPath) { $reportFile = $reportPath }
    $unityPath = $null
    if ($unity) { $unityPath = $unity.Path }
    Add-JsonLine -Path $RunLog -Object ([ordered]@{
        timestamp    = (Get-Date).ToString('o')
        status       = 'ok'
        name         = $name
        displayName  = $displayName
        vendor       = $vendor
        recipe       = $recipePath
        projectPath  = $projectPath
        rootSource   = $rootInfo.Source
        unityExe     = $unityPath
        unityVersion = $unityVersion
        packages     = @(@($packages.Keys) + @($packageFolders.Keys) | Sort-Object -Unique)
        imported     = @($unityPackages)
        stripped     = @($strippedRuns | ForEach-Object {
            [ordered]@{ source = $_.Source; output = $_.Output; dropped = $_.Dropped; assetsOut = $_.AssetsOut
                        relocated = $_.Relocated; stillReferenced = $_.StillReferenced } })
        importRuns   = @($importResults | ForEach-Object { [ordered]@{ label = $_.Label; minutes = $_.Minutes; errorLines = $_.ErrorLines; assetLines = $_.AssetLines } })
        report       = $reportFile
        avatars      = $avatarCount
        warnings     = $warningCount
        commit       = $commit
        minutes      = [math]::Round($clock.Elapsed.TotalMinutes, 1)
    })

    Write-Host ""
    Write-Host "########  Done: $projectPath" -ForegroundColor Magenta
    Write-PipelineSentinel DONE ([ordered]@{
        project  = $projectPath
        report   = $reportFile
        avatars  = $avatarCount
        warnings = $warningCount
        commit   = $commit
        runLog   = $RunLog
    })
    exit 0
}
catch {
    $message = $_.Exception.Message
    Write-Host ""
    Write-Host "Import failed: $message" -ForegroundColor Red
    if ($started) {
        try {
            Add-JsonLine -Path $RunLog -Object ([ordered]@{
                timestamp   = (Get-Date).ToString('o')
                status      = 'failed'
                name        = $name
                recipe      = $recipePath
                projectPath = $projectPath
                error       = $message
            })
        } catch { }
    }
    Write-PipelineSentinel ERROR $message
    exit 1
}
