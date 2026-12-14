# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Daily snapshot: commits every changed local-only git Unity project under the projects root.

.DESCRIPTION
  For every direct subfolder of the projects root that is a git repo:
    - refuses a repo that has a remote (unless -AllowRemote): these projects stay local-only
    - skips a project Unity has open (Temp\UnityLockfile is held), unless -IncludeOpen
    - git add -A, then a "backup <yyyy-MM-dd HH:mm>" commit only when something changed
      (no empty commits)
  Unity projects that are not git repos yet are listed at the end; run Initialize-ProjectGit.ps1
  once for them.

  With -BundleRoot, each repo's committed history is saved in a new, dated Git bundle.
  Previous bundles are preserved. Clone a bundle into a new folder to restore it.

  Projects root: -Root > env AVATAR_PIPELINE_PROJECTS_ROOT > the active profile's
  unity_projects_root (<AVATAR_PIPELINE_HOME or ~\.avatar-pipeline>).

  Ends with "[AVATAR_PIPELINE] DONE <json>". Exit code 0 when every repo was snapshotted (or
  skipped because Unity had it open); 1 when a repo failed, was refused because of a remote, or
  its backup bundle failed.

.PARAMETER Root
  Folder whose direct subfolders are Unity projects.

.PARAMETER BundleRoot
  Optional second location (another drive) for versioned Git bundles. Must be
  outside the projects root. A cloud-synced folder uploads purchased assets; pick a local disk
  unless that is what you want.

.PARAMETER LogFile
  Also append every output line, timestamped, to this file (useful under Task Scheduler).

.PARAMETER IncludeOpen
  Snapshot projects even while Unity has them open.

.PARAMETER AllowRemote
  Snapshot repos that have a remote. Only for projects with nothing purchased in them.

.PARAMETER NoSentinel
  Leave out the final [AVATAR_PIPELINE] DONE line.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Backup-AvatarProjects.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\Backup-AvatarProjects.ps1 -Root D:\VRChatProjects -BundleRoot E:\AvatarBackups -LogFile D:\VRChatProjects\backup.log
#>
[CmdletBinding()]
param(
    [string]$Root,
    [string]$BundleRoot,
    [string]$LogFile,
    [switch]$IncludeOpen,
    [switch]$AllowRemote,
    [switch]$NoSentinel
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- helpers (kept inline so this one file can be copied and scheduled on its own) -----------

function Write-Log {
    param([string]$Text, [string]$Color = 'Gray')
    Write-Host $Text -ForegroundColor $Color
    if ($LogFile) {
        $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + '  ' + $Text + "`r`n"
        # Explicit BOM-less UTF-8: Tee-Object and Out-File defaults in 5.1 mix in UTF-16.
        [IO.File]::AppendAllText($LogFile, $line, (New-Object Text.UTF8Encoding($false)))
    }
}

function Invoke-Git {
    <#  Runs git in a repo and returns stdout lines. Throws on a non-zero exit unless -AllowFailure.
        stderr is deliberately not redirected: in Windows PowerShell 5.1 that turns every line
        into an error record, which aborts a script running with ErrorActionPreference=Stop even
        when git succeeded. #>
    param([Parameter(Mandatory)][string]$Repo, [Parameter(Mandatory)][string[]]$GitArgs, [switch]$AllowFailure)

    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = & git -C $Repo @GitArgs } finally { $ErrorActionPreference = $old }
    if ($LASTEXITCODE -ne 0 -and -not $AllowFailure) {
        throw "git $($GitArgs -join ' ') failed with exit code $LASTEXITCODE"
    }
    if ($null -ne $out) { $out }
}


$SensitivePaths = @(':(icase,glob)**/.env', ':(icase,glob)**/.env.*', ':(icase,glob)**/.npmrc', ':(icase,glob)**/.mcp.json', ':(icase,glob)**/secrets/**', ':(icase,glob)**/.claude/settings.local.json', ':(icase,glob)**/*.key', ':(icase,glob)**/*.pem', ':(icase,glob)**/*.pfx', ':(icase,glob)**/*.p12')

function Assert-NoTrackedCredentials {
    param([Parameter(Mandatory)][string]$ProjectPath)
    $tracked = @(Invoke-Git $ProjectPath (@('ls-files', '--cached', '--') + $SensitivePaths))
    if ($tracked.Count -gt 0) {
        throw 'Credential-bearing paths are tracked. Review the index and history before taking a snapshot or making a bundle.'
    }
}

function Add-ProjectSnapshotFiles {
    param([Parameter(Mandatory)][string]$ProjectPath)
    $exclude = @($SensitivePaths | ForEach-Object { $_.Replace(':(icase,glob)', ':(exclude,icase,glob)') })
    Invoke-Git $ProjectPath (@('add', '-A', '--', '.') + $exclude) | Out-Null
    Assert-NoTrackedCredentials $ProjectPath
}

function Assert-NoCredentialHistory {
    param([Parameter(Mandatory)][string]$ProjectPath)
    $history = @(Invoke-Git $ProjectPath (@('log', '--all', '-1', '--format=%H', '--') + $SensitivePaths))
    if ($history.Count -gt 0) {
        throw 'Credential-bearing paths exist in Git history. Review the history before making a bundle.'
    }
}

function Get-IdentityArgs {
    <#  A commit needs user.name/user.email. On a machine where git was never configured, use a
        neutral local identity for these local-only commits instead of failing. #>
    param([Parameter(Mandatory)][string]$Repo)

    $email = @(Invoke-Git $Repo @('config', 'user.email') -AllowFailure)
    $name  = @(Invoke-Git $Repo @('config', 'user.name') -AllowFailure)
    if ($email.Count -gt 0 -and $name.Count -gt 0) { return @() }
    @('-c', 'user.name=Local Backup', '-c', 'user.email=backup@localhost')
}

function Test-UnityProjectOpen {
    <#  An open editor holds Temp\UnityLockfile exclusively. If the file can be opened with no
        sharing, the editor that wrote it is gone (stale lock). #>
    param([Parameter(Mandatory)][string]$ProjectPath)

    $lock = Join-Path $ProjectPath 'Temp\UnityLockfile'
    if (-not (Test-Path -LiteralPath $lock)) { return $false }
    try { $fs = [IO.File]::Open($lock, 'Open', 'ReadWrite', 'None'); $fs.Close(); return $false } catch { return $true }
}

function Resolve-ProjectsRoot {
    <#  -Root > env AVATAR_PIPELINE_PROJECTS_ROOT > active profile's unity_projects_root.
        Same order as tools\importer\src\ImporterCommon.ps1. #>
    param([string]$Explicit)

    if ($Explicit) { return [pscustomobject]@{ Path = $Explicit; Source = '-Root parameter' } }
    if ($env:AVATAR_PIPELINE_PROJECTS_ROOT) {
        return [pscustomobject]@{ Path = $env:AVATAR_PIPELINE_PROJECTS_ROOT; Source = 'env AVATAR_PIPELINE_PROJECTS_ROOT' }
    }
    $homeDir = $env:AVATAR_PIPELINE_HOME
    if (-not $homeDir) { $homeDir = Join-Path $HOME '.avatar-pipeline' }
    $pointer = Join-Path $homeDir 'active_profile'
    $why = "no active profile ($pointer does not exist)"
    if (Test-Path -LiteralPath $pointer -PathType Leaf) {
        $name = ([IO.File]::ReadAllText($pointer, [Text.Encoding]::UTF8)).Trim() -replace '\.json$', ''
        $file = Join-Path $homeDir "profiles\$name.json"
        $why = "active profile '$name' has no file at $file"
        if ($name -and (Test-Path -LiteralPath $file -PathType Leaf)) {
            $data = [IO.File]::ReadAllText($file, [Text.Encoding]::UTF8) | ConvertFrom-Json
            $prop = $data.PSObject.Properties['unity_projects_root']
            if ($prop -and $prop.Value) {
                return [pscustomobject]@{ Path = [string]$prop.Value; Source = "profile '$name' unity_projects_root" }
            }
            $why = "profile '$name' has an empty unity_projects_root"
        }
    }
    throw "No Unity projects root. Pass -Root <folder>, set AVATAR_PIPELINE_PROJECTS_ROOT, or set unity_projects_root in the active profile. Profile lookup: $why."
}

function Assert-PlainBackupPath([string]$Path) {
    # Check ancestors from the volume down before creating or writing a directory.
    $ancestors = New-Object 'System.Collections.Generic.Stack[string]'
    $dir = [IO.DirectoryInfo]::new($Path)
    while ($null -ne $dir) {
        $ancestors.Push($dir.FullName)
        $dir = $dir.Parent
    }
    foreach ($part in $ancestors) {
        $item = Get-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        if ($item -and (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $item.PSIsContainer)) {
            throw "Backup destination contains a link or a file: $part"
        }
    }
}

function Write-GitBackup {
    param([Parameter(Mandatory)][string]$ProjectPath, [Parameter(Mandatory)][string]$Destination)

    Assert-PlainBackupPath $Destination
    $version = '{0}-{1}' -f (Get-Date -Format 'yyyyMMdd-HHmmss'), ([guid]::NewGuid().ToString('N').Substring(0, 8))
    $folder = Join-Path $Destination $version
    New-Item -ItemType Directory -Path $folder -ErrorAction Stop | Out-Null
    $pending = Join-Path $folder 'project.bundle.partial'
    Invoke-Git $ProjectPath @('bundle', 'create', $pending, '--all', 'HEAD') | Out-Null
    Invoke-Git $ProjectPath @('bundle', 'verify', $pending) | Out-Null
    # File.Move fails if the final name already exists.
    [IO.File]::Move($pending, (Join-Path $folder 'project.bundle'))
}

# --- main ---------------------------------------------------------------------------------

try {
    if ($LogFile) {
        $logDir = Split-Path $LogFile -Parent
        if ($logDir -and -not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
    }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'git is not on PATH. Install Git for Windows first.' }

    $rootInfo = Resolve-ProjectsRoot -Explicit $Root
    if (-not (Test-Path -LiteralPath $rootInfo.Path -PathType Container)) {
        throw "Projects root '$($rootInfo.Path)' ($($rootInfo.Source)) does not exist."
    }
    $rootFull = [IO.Path]::GetFullPath($rootInfo.Path)
    Write-Log "Backup of $rootFull  ($($rootInfo.Source))" 'Cyan'

    $bundleDestination = $null
    $bundleError = $null
    if ($BundleRoot) {
        $bundleFull = [IO.Path]::GetFullPath($BundleRoot)
        $projectsPrefix = $rootFull.TrimEnd('\') + '\'
        $bundlesPrefix = $bundleFull.TrimEnd('\') + '\'
        if ($bundlesPrefix.StartsWith($projectsPrefix, [StringComparison]::OrdinalIgnoreCase)) {
            throw "-BundleRoot '$bundleFull' must be outside the projects root."
        }
        try {
            Assert-PlainBackupPath $bundleFull
            New-Item -ItemType Directory -Force -Path $bundleFull | Out-Null
            $bundleDestination = $bundleFull
            Write-Log "Bundle destination: $bundleDestination" 'Cyan'
        } catch {
            # Local snapshots still happen; the run just reports the missing bundle.
            $bundleError = "bundle destination unavailable ($bundleFull): $($_.Exception.Message)"
            Write-Log "WARNING: $bundleError" 'Yellow'
        }
    }

    $stamp   = Get-Date -Format 'yyyy-MM-dd HH:mm'
    $results = New-Object System.Collections.Generic.List[object]
    $notGit  = New-Object System.Collections.Generic.List[string]

    foreach ($dir in (Get-ChildItem -LiteralPath $rootFull -Directory | Sort-Object Name)) {
        $p = $dir.FullName
        if (-not (Test-Path -LiteralPath (Join-Path $p '.git'))) {
            if ((Test-Path -LiteralPath (Join-Path $p 'Assets')) -and (Test-Path -LiteralPath (Join-Path $p 'ProjectSettings'))) {
                $notGit.Add($dir.Name)
            }
            continue
        }

        $r = [pscustomobject]@{ Project = $dir.Name; Status = ''; Commit = ''; Bundle = ''; Detail = '' }
        try {
            $remotes = @(Invoke-Git $p @('remote'))
            if ($remotes.Count -gt 0 -and -not $AllowRemote) {
                $r.Status = 'refused-remote'
                $r.Detail = "has remote(s) $($remotes -join ', '); local-only policy (remove it, or -AllowRemote)"
            } elseif (-not $IncludeOpen -and (Test-UnityProjectOpen $p)) {
                $r.Status = 'skipped-open'
                $r.Detail = 'open in Unity'
            } else {
                Assert-NoTrackedCredentials $p
                Add-ProjectSnapshotFiles $p
                $pending = @(Invoke-Git $p @('status', '--porcelain'))
                if ($pending.Count -gt 0) {
                    Invoke-Git $p (@(Get-IdentityArgs $p) + @('commit', '--quiet', '-m', "backup $stamp")) | Out-Null
                    $r.Status = 'committed'
                    $r.Commit = [string](@(Invoke-Git $p @('rev-parse', '--short', 'HEAD'))[0])
                    $r.Detail = "$($pending.Count) path(s)"
                } else {
                    $r.Status = 'unchanged'
                }
            }

            if ($bundleDestination -and $r.Status -ne 'refused-remote') {
                $head = @(Invoke-Git $p @('rev-parse', '--verify', '--quiet', 'HEAD') -AllowFailure)
                if ($head.Count -gt 0) {
                    try {
                        Assert-NoTrackedCredentials $p
                        Assert-NoCredentialHistory $p
                        Write-GitBackup -ProjectPath $p -Destination (Join-Path $bundleDestination $dir.Name)
                        $r.Bundle = 'ok'
                    } catch {
                        $r.Bundle = 'failed'
                        $r.Detail = ($r.Detail + '; ' + $_.Exception.Message).Trim(' ', ';')
                    }
                }
            }
        } catch {
            $r.Status = 'failed'
            $r.Detail = $_.Exception.Message
        }
        $results.Add($r)

        $color = switch -Wildcard ($r.Status) { 'committed' { 'Green' } 'unchanged' { 'Gray' } 'skipped*' { 'Yellow' } default { 'Red' } }
        if ($r.Bundle -eq 'failed') { $color = 'Red' }
        Write-Log ('  {0,-32} {1,-15} {2,-9} {3,-7} {4}' -f $r.Project, $r.Status, $r.Commit, $r.Bundle, $r.Detail) $color
    }

    $count = { param($s) @($results | Where-Object { $_.Status -like $s }).Count }
    $summary = [ordered]@{
        root           = $rootFull
        repos          = $results.Count
        committed      = (& $count 'committed')
        unchanged      = (& $count 'unchanged')
        skippedOpen    = (& $count 'skipped-open')
        refused        = (& $count 'refused-remote')
        failed         = (& $count 'failed')
        bundleFailed   = @($results | Where-Object { $_.Bundle -eq 'failed' }).Count
        notInitialized = $notGit.Count
    }
    if ($bundleError) { $summary['bundleFailed'] = $summary['bundleFailed'] + 1 }

    Write-Log ''
    if ($notGit.Count -gt 0) {
        Write-Log ("Not git repos yet (run Initialize-ProjectGit.ps1 once): {0}" -f ($notGit -join ', ')) 'Yellow'
    }
    Write-Log ("Backup done: {0} committed, {1} unchanged, {2} skipped (open in Unity), {3} refused (remote), {4} failed, {5} bundle failure(s)." -f `
        $summary.committed, $summary.unchanged, $summary.skippedOpen, $summary.refused, $summary.failed, $summary.bundleFailed) 'Cyan'
    Write-Log 'Restore recipes: tools\backup\README.md' 'Gray'
    if (-not $NoSentinel) { Write-Log ('[AVATAR_PIPELINE] DONE ' + ($summary | ConvertTo-Json -Compress)) 'Gray' }

    if ($summary.failed -gt 0 -or $summary.refused -gt 0 -or $summary.bundleFailed -gt 0) { exit 1 }
    exit 0
}
catch {
    Write-Log "Backup failed: $($_.Exception.Message)" 'Red'
    if (-not $NoSentinel) { Write-Log "[AVATAR_PIPELINE] ERROR: $($_.Exception.Message)" 'Gray' }
    exit 1
}
