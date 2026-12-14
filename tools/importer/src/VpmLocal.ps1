# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Offline VPM (VRChat Package Manager) operations backed by the local Creator Companion package cache.

.DESCRIPTION
  The VRChat Creator Companion (VCC) and ALCOM share one data folder and keep every package they
  have ever installed there:
    %LOCALAPPDATA%\VRChatCreatorCompanion\Repos\<package-id>\vrc-get-<package-id>-<version>.zip
  Those zips are complete UPM packages (package.json at the archive root), which is exactly
  what has to land in <project>\Packages\<package-id>\.

  That means a project can be built with zero network access and zero VCC UI, which is what
  these functions do. No `vpm` CLI is needed.

  Limitation: a package that was never installed through VCC, ALCOM or the vrc-get CLI is not
  in the cache. Add it once to any project through one of those, and every recipe can use it
  from then on.
#>

Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'ImporterCommon.ps1')

$script:VccRoot   = Join-Path $env:LOCALAPPDATA 'VRChatCreatorCompanion'
$script:VccRepos  = Join-Path $script:VccRoot 'Repos'
$script:VccConfig = Join-Path $script:VccRoot 'settings.json'

# --- package cache ------------------------------------------------------------------------

function ConvertTo-SortableVersion {
    <#  Pads each numeric component so an ORDINAL string compare orders 1.1417.0 above 1.1279.0.
        Prerelease tags (-beta.2) sort below the matching release, per semver: '-' is below '~'
        in ordinal order, and '~' is appended to releases. #>
    param([Parameter(Mandatory)][string]$Version)

    $core, $pre = $Version -split '-', 2
    $padded = ($core -split '\.' | ForEach-Object {
        if ($_ -match '^\d+$') { $_.PadLeft(6, '0') } else { $_ }
    }) -join '.'
    if ($pre) { "$padded-$pre" } else { "$padded~" }
}

function Get-VpmCachedVersions {
    <#  Lists every version of a package present in the local cache, newest first. #>
    param([Parameter(Mandatory)][string]$PackageId)

    $dir = Join-Path $script:VccRepos $PackageId
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return }

    $byVersion = @{}
    foreach ($zip in (Get-ChildItem -LiteralPath $dir -Filter '*.zip' -ErrorAction SilentlyContinue)) {
        # Two naming schemes coexist in the cache: `vrc-get-<id>-<version>.zip` written by
        # VCC 2.x / ALCOM / vrc-get, and legacy `<id>-<version>[-vcc].zip` from VCC 1.x. The same
        # version can be present under both names; prefer the newer scheme.
        $n = $zip.BaseName
        $v = $null
        $modern = $false
        if ($n -match "^vrc-get-$([regex]::Escape($PackageId))-(.+)$") { $v = $matches[1]; $modern = $true }
        elseif ($n -match "^$([regex]::Escape($PackageId))-(.+)$")     { $v = $matches[1] -replace '-vcc$', '' }
        if (-not $v) { continue }
        if ($byVersion.ContainsKey($v) -and -not $modern) { continue }
        $byVersion[$v] = [pscustomobject]@{ Version = $v; Path = $zip.FullName; Sortable = (ConvertTo-SortableVersion $v) }
    }

    $list = New-Object System.Collections.Generic.List[object]
    foreach ($entry in $byVersion.Values) { $list.Add($entry) }
    # Ordinal on purpose: Sort-Object compares with the current culture, which gives '-' almost no
    # weight and ranked 10.2.0-beta.1 above 10.2.0.
    $list.Sort([Comparison[object]]{ param($x, $y) [string]::CompareOrdinal([string]$y.Sortable, [string]$x.Sortable) })
    $list.ToArray()
}

function Resolve-VpmPackage {
    <#  Picks a cached zip for a package: an exact version if asked, otherwise the newest. #>
    param(
        [Parameter(Mandatory)][string]$PackageId,
        [string]$Version = 'latest'
    )

    $available = @(Get-VpmCachedVersions -PackageId $PackageId)
    if ($available.Count -eq 0) {
        throw ("Package '$PackageId' is not in the local package cache ($script:VccRepos). Install it once " +
               "through the Creator Companion or ALCOM (any project will do), then re-run.")
    }

    if (-not $Version -or $Version -eq 'latest') { return $available[0] }

    $hit = $available | Where-Object { $_.Version -eq $Version } | Select-Object -First 1
    if (-not $hit) {
        throw "Package '$PackageId' version '$Version' is not cached. Cached: $(($available | ForEach-Object { $_.Version }) -join ', ')"
    }
    $hit
}

function Get-VpmPackageManifest {
    <#  Reads package.json straight out of the zip without extracting it. #>
    param([Parameter(Mandatory)][string]$ZipPath)

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $entry = $archive.Entries | Where-Object { $_.FullName -eq 'package.json' } | Select-Object -First 1
        if (-not $entry) { throw "No package.json at the root of '$ZipPath' - not a VPM package zip." }
        $reader = New-Object IO.StreamReader($entry.Open())
        try { $reader.ReadToEnd() | ConvertFrom-Json } finally { $reader.Dispose() }
    }
    finally { $archive.Dispose() }
}

function Install-VpmPackage {
    <#  Extracts one cached package into <project>\Packages\<id>\, replacing any existing copy.
        Returns the parsed package.json so the caller can build the manifest's locked section. #>
    param(
        [Parameter(Mandatory)][string]$ProjectPath,
        [Parameter(Mandatory)][string]$PackageId,
        [string]$Version = 'latest'
    )

    $resolved = Resolve-VpmPackage -PackageId $PackageId -Version $Version
    $manifest = Get-VpmPackageManifest -ZipPath $resolved.Path
    if ((Get-JsonProperty $manifest 'name') -ne $PackageId) {
        throw "Cached archive does not contain the requested package '$PackageId'."
    }
    $dest     = Join-Path $ProjectPath "Packages\$PackageId"

    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $dest | Out-Null

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($resolved.Path, $dest)

    [pscustomobject]@{
        Id           = $PackageId
        Version      = Get-JsonProperty $manifest 'version'
        Dependencies = Get-JsonProperty $manifest 'vpmDependencies'
        Source       = $resolved.Path
    }
}

function Get-FolderPackageManifest {
    <#  package.json of an installed package folder (for example <project>\Packages\<id>). #>
    param([Parameter(Mandatory)][string]$Folder)

    $pj = Join-Path $Folder 'package.json'
    if (-not (Test-Path -LiteralPath $pj -PathType Leaf)) { throw "No package.json in '$Folder' - not a package folder." }
    Read-JsonFile $pj
}

function Install-VpmPackageFromFolder {
    <#  Copies an installed package folder into <project>\Packages\<id>\, replacing any existing
        copy. Use a folder from your own licensed install only when its terms permit copying.
        Returns the same shape as Install-VpmPackage. #>
    param(
        [Parameter(Mandatory)][string]$ProjectPath,
        [Parameter(Mandatory)][string]$PackageId,
        [Parameter(Mandatory)][string]$Folder
    )

    $manifest = Get-FolderPackageManifest -Folder $Folder
    $name = [string](Get-JsonProperty $manifest 'name')
    if ($name -ne $PackageId) { throw "'$Folder' holds package '$name', not '$PackageId'." }

    $dest = Join-Path $ProjectPath "Packages\$PackageId"
    $from = [IO.Path]::GetFullPath($Folder).TrimEnd('\')
    if ($from -eq [IO.Path]::GetFullPath($dest).TrimEnd('\')) {
        throw "packageFolders entry for '$PackageId' points at the project being built; choose a permitted folder from another of your own licensed projects."
    }
    if (Test-Path -LiteralPath $dest) { Remove-Item -LiteralPath $dest -Recurse -Force }
    Copy-Item -LiteralPath $from -Destination $dest -Recurse -Force

    [pscustomobject]@{
        Id           = $PackageId
        Version      = Get-JsonProperty $manifest 'version'
        Dependencies = Get-JsonProperty $manifest 'vpmDependencies'
        Source       = $from
    }
}

function Write-VpmManifest {
    <#  Writes Packages\vpm-manifest.json in VCC's own shape: `dependencies` holds what was
        asked for explicitly, `locked` holds every installed package plus its dependency edges.
        Getting `locked` right is what stops VCC from re-resolving (and re-downloading) later. #>
    param(
        [Parameter(Mandatory)][string]$ProjectPath,
        [Parameter(Mandatory)][object[]]$Installed,
        [Parameter(Mandatory)][string[]]$ExplicitIds
    )

    $dependencies = [ordered]@{}
    $locked       = [ordered]@{}

    foreach ($p in $Installed) {
        $deps = [ordered]@{}
        if ($p.Dependencies) {
            foreach ($d in $p.Dependencies.PSObject.Properties) { $deps[$d.Name] = $d.Value }
        }
        $locked[$p.Id] = [ordered]@{ version = $p.Version; dependencies = $deps }
        if ($ExplicitIds -contains $p.Id) { $dependencies[$p.Id] = [ordered]@{ version = $p.Version } }
    }

    $manifest = [ordered]@{ dependencies = $dependencies; locked = $locked }
    $json     = $manifest | ConvertTo-Json -Depth 10
    $path     = Join-Path $ProjectPath 'Packages\vpm-manifest.json'
    [IO.File]::WriteAllText($path, $json, (New-Object Text.UTF8Encoding($false)))
    $path
}

function Test-VpmDependencies {
    <#  Reports vpmDependencies that no installed package satisfies. Purely advisory - it is
        the cheapest way to catch "I forgot NDMF" before Unity spends 20 minutes finding out. #>
    param([Parameter(Mandatory)][object[]]$Installed)

    $have = @{}
    foreach ($p in $Installed) { $have[$p.Id] = $p.Version }

    foreach ($p in $Installed) {
        if (-not $p.Dependencies) { continue }
        foreach ($d in $p.Dependencies.PSObject.Properties) {
            if (-not $have.ContainsKey($d.Name)) {
                [pscustomobject]@{ Package = $p.Id; Missing = $d.Name; Wanted = $d.Value }
            }
        }
    }
}

# --- project template ---------------------------------------------------------------------

function Resolve-VccTemplate {
    <#  The Creator Companion's Avatar project template. VCC ships it in its install folder and
        also keeps a copy in its data folder; ALCOM-only machines may have neither. #>
    param([string]$Explicit, [string]$Kind = 'Avatar')

    if ($Explicit) {
        $candidates = @([pscustomobject]@{ Path = $Explicit; Source = '-TemplatePath parameter' })
    } else {
        $candidates = @(
            [pscustomobject]@{ Path = (Join-Path $env:LOCALAPPDATA "Programs\VRChat Creator Companion\Templates\$Kind"); Source = 'Creator Companion install' },
            [pscustomobject]@{ Path = (Join-Path $script:VccRoot "VRCTemplates\$Kind"); Source = 'Creator Companion data folder' }
        )
    }
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath (Join-Path $c.Path 'ProjectSettings\ProjectVersion.txt') -PathType Leaf) { return $c }
    }
    throw ("VCC $Kind template not found (checked: $(($candidates | ForEach-Object { $_.Path }) -join '; ')). " +
           "Install the VRChat Creator Companion, pass -TemplatePath, or create an empty avatar project in ALCOM " +
           "at the target path, close ALCOM, and re-run with -Force to reuse it.")
}

# --- VCC / ALCOM project registration -----------------------------------------------------

function ConvertFrom-JsonStringBody {
    <#  Decodes the inside of a JSON string literal (no surrounding quotes). #>
    param([string]$Body)

    $sb = New-Object Text.StringBuilder
    $i = 0
    while ($i -lt $Body.Length) {
        $c = $Body[$i]
        if ($c -ne '\' -or $i + 1 -ge $Body.Length) { [void]$sb.Append($c); $i++; continue }
        $e = [string]$Body[$i + 1]
        switch -CaseSensitive ($e) {
            'n' { [void]$sb.Append("`n") }
            'r' { [void]$sb.Append("`r") }
            't' { [void]$sb.Append("`t") }
            'b' { [void]$sb.Append([char]8) }
            'f' { [void]$sb.Append([char]12) }
            'u' {
                if ($i + 5 -lt $Body.Length) {
                    [void]$sb.Append([char][Convert]::ToInt32($Body.Substring($i + 2, 4), 16))
                    $i += 4
                }
            }
            default { [void]$sb.Append($e) }   # \" \\ \/
        }
        $i += 2
    }
    $sb.ToString()
}

function ConvertTo-JsonStringLiteral {
    <#  Encodes a string as a JSON literal, quotes included. Non-ASCII stays raw UTF-8, which is
        what VCC and ALCOM write themselves. #>
    param([Parameter(Mandatory)][string]$Value)

    $sb = New-Object Text.StringBuilder
    [void]$sb.Append('"')
    foreach ($c in $Value.ToCharArray()) {
        $code = [int]$c
        if ($code -eq 34)     { [void]$sb.Append('\"') }
        elseif ($code -eq 92) { [void]$sb.Append('\\') }
        elseif ($code -lt 32) { [void]$sb.Append(('\u{0:x4}' -f $code)) }
        else                  { [void]$sb.Append($c) }
    }
    [void]$sb.Append('"')
    $sb.ToString()
}

function Get-VccUserProjectsArray {
    <#  Locates the "userProjects" array in the settings TEXT with a small string-aware scanner, so
        nothing else in the document is parsed or re-serialised. Returns $null when absent. #>
    param([Parameter(Mandatory)][string]$Text)

    $m = [regex]::Match($Text, '"userProjects"\s*:\s*\[')
    if (-not $m.Success) { return $null }

    $open      = $m.Index + $m.Length - 1
    $items     = New-Object System.Collections.Generic.List[string]
    $firstItem = -1
    $close     = -1
    $inString  = $false
    $start     = 0
    $i = $open + 1
    while ($i -lt $Text.Length) {
        $c = $Text[$i]
        if ($inString) {
            if ($c -eq '\') { $i += 2; continue }
            if ($c -eq '"') {
                $inString = $false
                $items.Add((ConvertFrom-JsonStringBody $Text.Substring($start, $i - $start)))
            }
            $i++
            continue
        }
        if ($c -eq '"') {
            $inString = $true
            $start = $i + 1
            if ($firstItem -lt 0) { $firstItem = $i }
        } elseif ($c -eq ']') {
            $close = $i
            break
        }
        $i++
    }
    if ($close -lt 0) { return $null }

    [pscustomobject]@{ KeyIndex = $m.Index; Open = $open; Close = $close; FirstItem = $firstItem; Items = $items.ToArray() }
}

function Get-NormalizedProjectPath {
    param([Parameter(Mandatory)][string]$Path)
    try { $full = [IO.Path]::GetFullPath($Path) } catch { $full = $Path }
    $full.TrimEnd('\', '/')
}

function Get-VccRunningApps {
    <#  VCC and ALCOM keep their settings in memory and can write them back on exit, which would
        drop a registration made behind their back. #>
    @(Get-Process -Name 'CreatorCompanion', 'ALCOM', 'vrc-get-gui' -ErrorAction SilentlyContinue |
        ForEach-Object { $_.ProcessName } | Sort-Object -Unique)
}

function Register-VccProject {
    <#  Adds the project to the Creator Companion's settings.json so it shows up in the Projects list
        of VCC and ALCOM (both read this one file, and their Refresh never scans the disk).

        The settings file can store package source credentials. Splice the new path
        into the userProjects array to preserve the encoding and unrelated settings.
        Before writing, create a timestamped backup with the same access controls.
        Returns: registered, already-registered, would-register, apps-running, settings-not-found,
        no-userProjects, unreadable, validation-failed. #>
    param(
        [Parameter(Mandatory)][string]$ProjectPath,
        [string]$SettingsPath = $script:VccConfig,
        [switch]$WhatIfOnly,
        [switch]$IgnoreRunningApps
    )

    if (-not (Test-Path -LiteralPath $SettingsPath -PathType Leaf)) { return 'settings-not-found' }

    $bytes  = [IO.File]::ReadAllBytes($SettingsPath)
    $hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    $offset = 0
    if ($hasBom) { $offset = 3 }
    try {
        # Strict decoder: if the file is not valid UTF-8, leave it alone rather than guess.
        $text = (New-Object Text.UTF8Encoding($false, $true)).GetString($bytes, $offset, $bytes.Length - $offset)
    } catch {
        return 'unreadable'
    }

    $array = Get-VccUserProjectsArray -Text $text
    if ($null -eq $array) { return 'no-userProjects' }

    $full = Get-NormalizedProjectPath $ProjectPath
    foreach ($item in $array.Items) {
        if ([string]::Equals((Get-NormalizedProjectPath $item), $full, [StringComparison]::OrdinalIgnoreCase)) {
            return 'already-registered'
        }
    }

    if ($WhatIfOnly) { return 'would-register' }
    if (-not $IgnoreRunningApps -and @(Get-VccRunningApps).Count -gt 0) { return 'apps-running' }

    # Splice the new path in as the first element, reusing the file's own whitespace.
    $literal = ConvertTo-JsonStringLiteral $full
    if ($array.Items.Count -gt 0) {
        $lead    = $text.Substring($array.Open + 1, $array.FirstItem - $array.Open - 1)
        $newText = $text.Substring(0, $array.Open + 1) + $lead + $literal + ',' + $text.Substring($array.Open + 1)
    } else {
        $newline   = if ($text.Contains("`r`n")) { "`r`n" } else { "`n" }
        $lineStart = $text.LastIndexOf([char]10, $array.KeyIndex) + 1
        $keyIndent = ([regex]::Match($text.Substring($lineStart, $array.KeyIndex - $lineStart), '^[ \t]*')).Value
        $itemIndent = if ($keyIndent) { $keyIndent + $keyIndent } else { '  ' }
        $newText = $text.Substring(0, $array.Open + 1) + $newline + $itemIndent + $literal + $newline + $keyIndent + $text.Substring($array.Close)
    }

    # Validate before touching the file: the array must have grown by exactly our path.
    $check = Get-VccUserProjectsArray -Text $newText
    if ($null -eq $check -or $check.Items.Count -ne $array.Items.Count + 1 -or
        -not [string]::Equals((Get-NormalizedProjectPath $check.Items[0]), $full, [StringComparison]::OrdinalIgnoreCase)) {
        return 'validation-failed'
    }

    $current = [IO.File]::ReadAllBytes($SettingsPath)
    if ([Convert]::ToBase64String($current) -cne [Convert]::ToBase64String($bytes)) {
        throw 'Creator Companion settings changed while preparing registration. Retry with the app closed.'
    }

    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fffffff'
    $backup = "$SettingsPath.bak-$stamp"
    $tmp = "$SettingsPath.tmp-$([Guid]::NewGuid().ToString('N'))"
    $acl = Get-Acl -LiteralPath $SettingsPath
    $backupFile = [IO.FileStream]::new($backup, [IO.FileMode]::CreateNew,
        [Security.AccessControl.FileSystemRights]::Write, [IO.FileShare]::None, 4096,
        [IO.FileOptions]::None, $acl)
    try { $backupFile.Write($bytes, 0, $bytes.Length) } finally { $backupFile.Dispose() }

    try {
        $pending = [IO.FileStream]::new($tmp, [IO.FileMode]::CreateNew,
            [Security.AccessControl.FileSystemRights]::Write, [IO.FileShare]::None, 4096,
            [IO.FileOptions]::None, $acl)
        try {
            $writer = [IO.StreamWriter]::new($pending, [Text.UTF8Encoding]::new($hasBom))
            try { $writer.Write($newText) } finally { $writer.Dispose() }
        } finally { $pending.Dispose() }
        if (-not $IgnoreRunningApps -and @(Get-VccRunningApps).Count -gt 0) { return 'apps-running' }
        $current = [IO.File]::ReadAllBytes($SettingsPath)
        if ([Convert]::ToBase64String($current) -cne [Convert]::ToBase64String($bytes)) {
            throw 'Creator Companion settings changed before replacement. Retry with the app closed.'
        }
        [IO.File]::Replace($tmp, $SettingsPath, [NullString]::Value)
    } finally {
        if ([IO.File]::Exists($tmp)) { [IO.File]::Delete($tmp) }
    }
    'registered'
}
