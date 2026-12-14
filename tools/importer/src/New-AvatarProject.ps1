# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Creates a VRChat avatar Unity project from the VCC template and installs VPM packages offline.

.DESCRIPTION
  Copies the Creator Companion's Avatar template to <projects root>\<Name>, installs the given
  packages from the local package cache (see VpmLocal.ps1), registers the project with VCC/ALCOM,
  and makes it a local-only git repo with a scaffold commit (tools\backup\Initialize-ProjectGit.ps1).

  Projects root: -Root > env AVATAR_PIPELINE_PROJECTS_ROOT > the active profile's unity_projects_root.
  The project path is the last object written to the output stream.

  -PackageFolders maps a package ID to a folder from your own licensed install where
  its terms permit copying.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -Command "& .\New-AvatarProject.ps1 -Name ExampleAvatar -Packages @{ 'com.vrcfury.vrcfury' = 'latest' }"
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -Command "& .\New-AvatarProject.ps1 -Name ExampleAvatar -PackageFolders @{ 'com.poiyomi.toon' = 'D:\VRChatProjects\ExampleBase\Packages\com.poiyomi.toon' }"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Name,
    [string]$Root,
    [hashtable]$Packages = @{},
    [hashtable]$PackageFolders = @{},
    [string]$TemplatePath,
    [switch]$NoGit,
    [switch]$NoRegister,
    [switch]$Force
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'VpmLocal.ps1')

$rootInfo = Resolve-ProjectsRoot -Explicit $Root
if (-not (Test-Path -LiteralPath $rootInfo.Path -PathType Container)) {
    throw "Projects root '$($rootInfo.Path)' ($($rootInfo.Source)) does not exist. Create the folder first."
}
$ProjectPath = Join-Path $rootInfo.Path $Name

Write-Host "=== Creating avatar project '$Name'" -ForegroundColor Cyan
Write-Host "  projects root: $($rootInfo.Path)  ($($rootInfo.Source))"

if (Test-Path -LiteralPath $ProjectPath) {
    if (-not $Force) { throw "'$ProjectPath' already exists. Pass -Force to reuse it." }
    if (-not (Test-Path -LiteralPath (Join-Path $ProjectPath 'ProjectSettings\ProjectVersion.txt'))) {
        throw "'$ProjectPath' exists but is not a Unity project (no ProjectSettings\ProjectVersion.txt). Remove it or pick another name."
    }
    if (Test-UnityProjectOpen $ProjectPath) {
        throw "Unity has '$ProjectPath' open. Close it before installing packages into it."
    }
    Write-Host "  reusing existing directory (-Force)" -ForegroundColor Yellow
} else {
    $template = Resolve-VccTemplate -Explicit $TemplatePath
    Copy-Item -LiteralPath $template.Path -Destination $ProjectPath -Recurse -Force
    # The template ships a package.json marking it as a ProjectTemplate; a real project
    # has no business claiming that identity, and Unity will try to parse it.
    Remove-Item -LiteralPath (Join-Path $ProjectPath 'package.json') -Force -ErrorAction SilentlyContinue
    Write-Host "  copied template -> $ProjectPath  ($($template.Source))" -ForegroundColor Green
}

# --- packages -------------------------------------------------------------------------
$installed = @()
foreach ($id in ($Packages.Keys | Sort-Object)) {
    if ($PackageFolders.ContainsKey($id)) { continue }   # the folder copy below wins
    $ver = [string]$Packages[$id]
    $p   = Install-VpmPackage -ProjectPath $ProjectPath -PackageId $id -Version $ver
    $installed += $p
    Write-Host ("  + {0,-46} {1}" -f $p.Id, $p.Version) -ForegroundColor Green
}
foreach ($id in ($PackageFolders.Keys | Sort-Object)) {
    $p = Install-VpmPackageFromFolder -ProjectPath $ProjectPath -PackageId $id -Folder ([string]$PackageFolders[$id])
    $installed += $p
    Write-Host ("  + {0,-46} {1}  (copied from {2})" -f $p.Id, $p.Version, $p.Source) -ForegroundColor Green
}

if ($installed.Count) {
    $explicit = [string[]]@(@($Packages.Keys) + @($PackageFolders.Keys) | Sort-Object -Unique)
    Write-VpmManifest -ProjectPath $ProjectPath -Installed $installed -ExplicitIds $explicit | Out-Null
    Write-Host "  wrote Packages\vpm-manifest.json ($($installed.Count) locked)" -ForegroundColor Green

    $missing = @(Test-VpmDependencies -Installed $installed)
    foreach ($m in $missing) {
        Write-Warning "  $($m.Package) wants $($m.Missing) $($m.Wanted) - not installed"
    }
}

# --- VCC / ALCOM ----------------------------------------------------------------------
if ($NoRegister) {
    Write-Host "  VCC/ALCOM: skipped (-NoRegister). Add the project from the app's Projects page." -ForegroundColor Yellow
} else {
    $reg = Register-VccProject -ProjectPath $ProjectPath
    switch ($reg) {
        'registered'         { Write-Host "  VCC/ALCOM: registered (previous settings.json kept as settings.json.bak-*)" -ForegroundColor Green }
        'already-registered' { Write-Host "  VCC/ALCOM: already registered" -ForegroundColor Green }
        'apps-running'       {
            Write-Warning ("  VCC/ALCOM is running, so its settings.json was not edited (the app can overwrite it on exit). " +
                           "Add the project from the app's Projects page (Add Existing Project), or close the app and re-run with -Force.")
        }
        default {
            Write-Warning "  VCC/ALCOM: not registered ($reg). Add the project from the app's Projects page (Add Existing Project)."
        }
    }
}

# --- local-only git -------------------------------------------------------------------
if ($NoGit) {
    Write-Host "  git: skipped (-NoGit)" -ForegroundColor Yellow
} else {
    $initGit = Join-Path (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent) 'backup\Initialize-ProjectGit.ps1'
    if (-not (Test-Path -LiteralPath $initGit -PathType Leaf)) {
        throw "Missing $initGit. Pass -NoGit to skip the local git repo."
    }
    & $initGit -Path $ProjectPath -Message 'Project scaffold: VCC avatar template + VPM packages' -NoSentinel | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "  git: the scaffold was not committed (see the messages above)."
    }
}

Write-Host "=== Project ready: $ProjectPath" -ForegroundColor Cyan
$ProjectPath
