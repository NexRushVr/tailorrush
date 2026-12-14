# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Compile-check Unity editor C# without launching Unity.

.DESCRIPTION
  Compiles the given source folders with Unity's bundled Roslyn compiler against
  the reference assemblies of a real avatar project (Unity modules, the project's
  Library/ScriptAssemblies, and managed DLLs shipped inside its packages).

  Use it before copying editor scripts into a project, or after editing them, to
  catch compile errors in seconds instead of waiting for a Unity domain reload.

  Nothing in the project is modified. Output goes to a temp folder.

.PARAMETER Project
  A Unity avatar project that has finished compiling (it needs Library/ScriptAssemblies).
  It should have the packages the scripts use (VRChat SDK, VRCFury, ...).

.PARAMETER Source
  One or more folders of .cs files to compile together. Defaults to this repo's
  tools/unity/Editor (Core, UI, Variants, Importer).

.PARAMETER UnityEditorDir
  The Unity "Editor" folder. Auto-detected from the project's ProjectVersion.txt
  under the default Unity Hub install path, or taken from $env:UNITY_EDITOR_DIR.

.PARAMETER Define
  Extra scripting define symbols.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project D:\VRChatProjects\MyAvatar

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project D:\VRChatProjects\MyAvatar -Source .\tools\unity\Editor\Variants
#>
param(
    [Parameter(Mandatory = $true)] [string]$Project,
    [string[]]$Source = @(),
    [string]$UnityEditorDir = "",
    [string[]]$Define = @(),
    [switch]$ShowWarnings
)

$ErrorActionPreference = 'Stop'

$scriptAssemblies = Join-Path $Project 'Library\ScriptAssemblies'
if (-not (Test-Path -LiteralPath $scriptAssemblies -PathType Container)) {
    [Console]::Error.WriteLine("Open '$Project' in Unity and let it finish compiling first. This check needs Library/ScriptAssemblies.")
    exit 1
}

if ($Source.Count -eq 0) {
    $repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
    $Source = @(Join-Path $repo 'tools\unity\Editor')
}

# --- Locate the Unity editor -------------------------------------------------
if (-not $UnityEditorDir) {
    if ($env:UNITY_EDITOR_DIR) {
        $UnityEditorDir = $env:UNITY_EDITOR_DIR
    } else {
        $pv = Join-Path $Project 'ProjectSettings\ProjectVersion.txt'
        $ver = (Select-String -Path $pv -Pattern '^m_EditorVersion:\s*(\S+)').Matches[0].Groups[1].Value
        $UnityEditorDir = Join-Path $env:ProgramFiles "Unity\Hub\Editor\$ver\Editor"
    }
}
$data = Join-Path $UnityEditorDir 'Data'
$dotnet = Join-Path $data 'NetCoreRuntime\dotnet.exe'
$csc = Join-Path $data 'DotNetSdkRoslyn\csc.dll'
foreach ($p in @($dotnet, $csc)) {
    if (-not (Test-Path $p)) { throw "Unity compiler not found: $p (pass -UnityEditorDir)" }
}

# --- Collect reference assemblies (first occurrence of a name wins) ----------
function Test-ManagedAssembly([string]$path) {
    try { [void][System.Reflection.AssemblyName]::GetAssemblyName($path); return $true } catch { return $false }
}

$refs = [ordered]@{}
function Add-Refs([string[]]$paths, [switch]$CheckManaged) {
    foreach ($p in $paths) {
        $name = [System.IO.Path]::GetFileNameWithoutExtension($p)
        if ($refs.Contains($name)) { continue }
        if ($CheckManaged -and -not (Test-ManagedAssembly $p)) { continue }
        $refs[$name] = $p
    }
}

$api = Join-Path $data 'UnityReferenceAssemblies\unity-4.8-api'
Add-Refs (Get-ChildItem $api -Filter *.dll | ForEach-Object FullName)
Add-Refs (Get-ChildItem (Join-Path $api 'Facades') -Filter *.dll | ForEach-Object FullName)
Add-Refs (Get-ChildItem (Join-Path $data 'Managed\UnityEngine') -Filter *.dll | ForEach-Object FullName)

# Project-compiled assemblies, minus the loose-script assemblies (they may hold
# older copies of the very scripts being checked).
$scriptAsm = Get-ChildItem -LiteralPath $scriptAssemblies -Filter *.dll |
    Where-Object { $_.Name -notlike 'Assembly-CSharp*' } | ForEach-Object FullName
Add-Refs $scriptAsm

foreach ($root in @((Join-Path $Project 'Packages'), (Join-Path $Project 'Library\PackageCache'))) {
    if (Test-Path $root) {
        $dlls = Get-ChildItem $root -Recurse -Filter *.dll -ErrorAction SilentlyContinue | ForEach-Object FullName
        Add-Refs $dlls -CheckManaged
    }
}

# --- Sources -----------------------------------------------------------------
$files = @()
foreach ($s in $Source) {
    if (-not (Test-Path $s)) { throw "Source folder not found: $s" }
    $files += Get-ChildItem $s -Recurse -Filter *.cs | ForEach-Object FullName
}
if ($files.Count -eq 0) { throw "No .cs files found in: $($Source -join ', ')" }

$defines = @('UNITY_EDITOR', 'UNITY_EDITOR_WIN', 'UNITY_2022_3', 'UNITY_2022_3_OR_NEWER', 'UNITY_2021_3_OR_NEWER',
             'UNITY_2020_3_OR_NEWER', 'UNITY_2019_4_OR_NEWER', 'NET_4_6', 'VRC_SDK_VRCSDK3') + $Define

# --- Compile -----------------------------------------------------------------
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("unity-compile-check-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
$rsp = Join-Path $tmp 'check.rsp'
$lines = @('-nologo', '-noconfig', '-nostdlib+', '-target:library', '-langversion:9.0', '-deterministic',
           '-nowarn:1701,1702,0618,0649,0169,0414,0219,0162',
           ('-define:' + ($defines -join ';')),
           ('-out:"' + (Join-Path $tmp 'check.dll') + '"'))
$lines += $refs.Values | ForEach-Object { '-r:"' + $_ + '"' }
$lines += $files | ForEach-Object { '"' + $_ + '"' }
# Roslyn reads response files as UTF-8; write without a BOM.
[System.IO.File]::WriteAllLines($rsp, $lines, (New-Object System.Text.UTF8Encoding($false)))

Write-Host ("Compiling {0} files against {1} references (Unity {2})" -f $files.Count, $refs.Count, (Split-Path (Split-Path $UnityEditorDir -Parent) -Leaf))
$output = & $dotnet $csc "@$rsp" 2>&1 | ForEach-Object { "$_" }
$code = $LASTEXITCODE

$errors = $output | Where-Object { $_ -match ': error ' }
$warnings = $output | Where-Object { $_ -match ': warning ' }
if ($ShowWarnings) { $warnings | ForEach-Object { Write-Host $_ } }
$errors | ForEach-Object { Write-Host $_ -ForegroundColor Red }

Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue

if ($code -ne 0 -or $errors) {
    Write-Host ("FAILED: {0} error(s), {1} warning(s)" -f @($errors).Count, @($warnings).Count) -ForegroundColor Red
    exit 1
}
Write-Host ("OK: 0 errors, {0} warning(s)" -f @($warnings).Count) -ForegroundColor Green
exit 0
