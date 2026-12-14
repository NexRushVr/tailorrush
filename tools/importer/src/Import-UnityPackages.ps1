# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Imports .unitypackage files into a project with Unity in batch mode, one at a time.

.DESCRIPTION
  Uses Unity's documented `-importPackage` switch, which blocks until the import finishes
  (unlike AssetDatabase.ImportPackage from -executeMethod, which queues the work and can be
  cut short by -quit). Each package gets its own Unity run and its own log so a failure is
  attributable to a single package.

  A fresh project is warmed up first: the very first launch has to import the VRChat SDK and
  the shader packages, and folding that into the first package import makes the log unreadable.

  Each import log is also counted for "Start importing Assets/" lines after Unity's "Import
  package from" line (AssetLines). Unity skips a package it cannot read without any error, for
  example a rewritten package whose gzip header carries a file name, so 0 is warned about.

  Unity editor: -UnityExe > env AVATAR_PIPELINE_UNITY_EXE > the Unity Hub install matching the
  project's ProjectSettings\ProjectVersion.txt (default 2022.3.22f1).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Import-UnityPackages.ps1 -ProjectPath D:\VRChatProjects\ExampleAvatar -PackagePaths D:\Downloads\ExampleAvatar.unitypackage
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$ProjectPath,
    [Parameter(Mandatory)][string[]]$PackagePaths,
    [string]$UnityExe,
    [string]$LogDir,
    [int]$TimeoutMinutes = 60,
    [switch]$SkipWarmup
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'ImporterCommon.ps1')

if (-not (Test-Path -LiteralPath $ProjectPath -PathType Container)) { throw "Project not found at '$ProjectPath'." }

$wantedVersion = Get-ProjectEditorVersion $ProjectPath
if (-not $wantedVersion) { $wantedVersion = $script:DefaultUnityVersion }
$UnityExe = (Resolve-UnityExe -Explicit $UnityExe -Version $wantedVersion).Path

if (-not $LogDir) { $LogDir = Join-Path $ProjectPath 'Logs\import' }
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# Two editors on one project corrupts the Library. Unity holds this lock while open.
if (Test-UnityProjectOpen $ProjectPath) {
    throw "Unity already has '$ProjectPath' open. Close it before importing."
}

function Invoke-UnityRun {
    param([string]$Label, [string[]]$ExtraArgs, [int]$Minutes)

    $log = Join-Path $LogDir "$Label.log"
    # Not $args - that is an automatic variable inside a function.
    $unityArgs = @('-batchmode', '-nographics', '-quit', '-silent-crashes',
                   '-projectPath', $ProjectPath, '-logFile', $log) + $ExtraArgs

    Write-Host "  -> unity $Label ..." -NoNewline
    $sw   = [Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $UnityExe -ArgumentList (ConvertTo-CommandLine $unityArgs) -PassThru -WindowStyle Hidden
    # Touch the handle while the process is alive, or ExitCode can come back empty later.
    $null = $proc.Handle

    if (-not $proc.WaitForExit($Minutes * 60 * 1000)) {
        try { $proc.Kill() } catch {}
        throw "Unity run '$Label' exceeded $Minutes minutes; killed. See $log"
    }
    $sw.Stop()

    $code = $proc.ExitCode
    $mins = [math]::Round($sw.Elapsed.TotalMinutes, 1)
    if ($code -ne 0) {
        Write-Host " FAILED (exit $code, ${mins}m)" -ForegroundColor Red
        # Write-Host, not the output stream: this is a diagnostic, and the caller collects
        # this function's output into the results array.
        Get-Content -LiteralPath $log -Tail 40 -Encoding UTF8 -ErrorAction SilentlyContinue |
            Where-Object { $_.Trim() } | ForEach-Object { Write-Host "     $_" }
        throw "Unity run '$Label' failed with exit code $code. Log: $log"
    }
    Write-Host " ok (${mins}m)" -ForegroundColor Green

    # Compile errors do not fail the exit code on an import-only run, so surface them here.
    $errors = @(Select-String -LiteralPath $log -Pattern 'error CS\d+|Fatal Error|Unhandled Exception' -ErrorAction SilentlyContinue)
    if ($errors.Count) {
        Write-Warning "  $($errors.Count) error line(s) in $Label.log:"
        $errors | Select-Object -First 8 | ForEach-Object { Write-Host "     $($_.Line.Trim())" }
    }

    # An unreadable package "imports" in seconds with exit 0 and no errors. Count what arrived.
    $assetLines = $null
    if ($ExtraArgs -contains '-importPackage') {
        $assetLines = Get-ImportedAssetCount -LogPath $log
        if ($assetLines -eq 0) {
            Write-Warning ("  $Label.log has no 'Start importing Assets/' lines after the import started: Unity " +
                           "imported nothing. Either every asset was already in the project unchanged (a " +
                           "re-import), or Unity could not read the package. A rewritten package whose gzip " +
                           "header carries a file name is skipped silently: byte 3 of the file must be 0 " +
                           "(strip_unitypackage.py writes it that way).")
        }
    }
    [pscustomobject]@{ Label = $Label; ExitCode = $code; Minutes = $mins; Log = $log; ErrorLines = $errors.Count; AssetLines = $assetLines }
}

Write-Host "  unity editor: $UnityExe"
$results = @()

if (-not $SkipWarmup) {
    Write-Host "=== Warm-up (resolve packages, build Library)" -ForegroundColor Cyan
    $results += Invoke-UnityRun -Label '00-warmup' -ExtraArgs @() -Minutes $TimeoutMinutes
}

Write-Host "=== Importing $($PackagePaths.Count) package(s)" -ForegroundColor Cyan
$i = 0
foreach ($pkg in $PackagePaths) {
    $i++
    if (-not (Test-Path -LiteralPath $pkg -PathType Leaf)) { throw "Package not found: $pkg" }
    $name  = [IO.Path]::GetFileNameWithoutExtension($pkg)
    $label = '{0:D2}-{1}' -f $i, ($name -replace '[^A-Za-z0-9]+', '-')
    $size  = [math]::Round((Get-Item -LiteralPath $pkg).Length / 1MB, 1)
    Write-Host "  [$i/$($PackagePaths.Count)] $name ($size MB)"
    $results += Invoke-UnityRun -Label $label -ExtraArgs @('-importPackage', $pkg) -Minutes $TimeoutMinutes
}

Write-Host "=== Import complete" -ForegroundColor Cyan
$results | Format-Table Label, ExitCode, Minutes, ErrorLines, AssetLines -AutoSize | Out-String | Write-Host
$results
