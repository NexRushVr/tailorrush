# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Headless Blender smoke test for the outfit pipeline on a synthetic avatar
  (no purchased assets).

.DESCRIPTION
  Builds, in a temp folder, a synthetic base avatar (armature "SynthRig",
  body mesh "SynthBody" - deliberately not the "Body"/"Armature" defaults) and
  a vendor-style outfit FBX ("Shirt" + rigid "Glasses", vendor rig 3 cm higher
  with an extra Hem_Root -> Hem_Tip chain). Then, launching Blender the way the
  orchestrator does (blender --background <base.blend> --python <script> -- <args>):

    (a) full automatic fit   tools/blender/outfit_pipeline_cli.py
    (b) checkpoint graft     tools/blender/checkpoint_pipeline.py --checkpoint-only
    (c) every probe          tools/blender/probes/probe_*.py
    (d) the graft-flow fit tools in tools/blender/fit, in flow order, on their
        own synthetic fixture (tools/dev/blender_smoke/fit_tools_smoke.py);
        skip with -SkipFitTools

  The orchestrator's launch loads the user's add-ons, so (a) and (b) run a
  second time with --factory-startup to exercise the no-add-on fallbacks
  (no Elastic Clothing Fit, built-in Data Transfer instead of Robust Weight
  Transfer).

  Per step: the DONE sentinel must arrive; for (a)/(b) the exported FBX must
  exist and, re-imported into a clean Blender, contain the base armature and
  the outfit meshes but not the body, with vertex groups that carry weights
  and match armature bones. The fit/weight path each run used is printed and
  checked against the add-ons the probe found; the full fit must report how far
  Elastic Clothing Fit moved each garment and leave no garment skinned to a single
  bone. All outputs go to a temp dir
  with a temp AVATAR_PIPELINE_HOME. Prints PASS/FAIL per check; exits 1 on
  any failure.

.PARAMETER FactoryAddons
  Optional comma-separated modules to load on the first pass with factory startup.

.PARAMETER BlenderExe
  Blender executable. Default: env AVATAR_PIPELINE_BLENDER_EXE, else the
  newest Blender under Program Files\Blender Foundation.

.PARAMETER PipelineTimeoutSec
  Timeout per pipeline run (a/b).

.PARAMETER ProbeTimeoutSec
  Timeout per probe, fixture build and FBX verification run.

.PARAMETER KeepTemp
  Keep the temp folder even when every check passes (it is always kept on
  failure).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/blender-smoke-test.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/blender-smoke-test.ps1 -BlenderExe "C:\Program Files\Blender Foundation\Blender 4.5\blender.exe" -KeepTemp
#>
param(
    [string]$BlenderExe = "",
    [string]$FactoryAddons = "",
    [int]$PipelineTimeoutSec = 1200,
    [int]$ProbeTimeoutSec = 300,
    [switch]$KeepTemp,
    [switch]$SkipFitTools
)

$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$BlenderScripts = Join-Path $RepoRoot 'tools\blender'
$ProbeDir = Join-Path $BlenderScripts 'probes'
$SmokeDir = Join-Path $PSScriptRoot 'blender_smoke'
$SentinelDone = '[AVATAR_PIPELINE] DONE '
$SentinelError = '[AVATAR_PIPELINE] ERROR:'

$script:Checks = New-Object System.Collections.Generic.List[object]

function Resolve-BlenderExe([string]$Explicit) {
    if ($Explicit) { return $Explicit }
    if ($env:AVATAR_PIPELINE_BLENDER_EXE) { return $env:AVATAR_PIPELINE_BLENDER_EXE }
    $roots = @()
    if ($env:ProgramFiles) { $roots += (Join-Path $env:ProgramFiles 'Blender Foundation') }
    if (${env:ProgramFiles(x86)}) { $roots += (Join-Path ${env:ProgramFiles(x86)} 'Blender Foundation') }
    $candidates = @()
    foreach ($root in $roots) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        foreach ($dir in Get-ChildItem -LiteralPath $root -Directory) {
            $exe = Join-Path $dir.FullName 'blender.exe'
            if (-not (Test-Path -LiteralPath $exe)) { continue }
            $m = [regex]::Match($dir.Name, '(\d+)\.(\d+)')
            $ver = [version]'0.0'
            if ($m.Success) { $ver = [version]("{0}.{1}" -f $m.Groups[1].Value, $m.Groups[2].Value) }
            $candidates += [pscustomobject]@{ Exe = $exe; Version = $ver }
        }
    }
    $best = $candidates | Sort-Object Version -Descending | Select-Object -First 1
    if ($best) { return $best.Exe }
    return $null
}

function ConvertTo-ArgString([string[]]$Items) {
    # Windows command-line quoting (CommandLineToArgvW rules).
    $parts = foreach ($item in $Items) {
        if ($null -eq $item -or $item -eq '') { '""'; continue }
        if ($item -notmatch '[\s"]') { $item; continue }
        $escaped = $item -replace '(\\*)"', '$1$1\"'
        $escaped = $escaped -replace '(\\+)$', '$1$1'
        '"' + $escaped + '"'
    }
    return ($parts -join ' ')
}

function Invoke-Blender {
    param([string]$Label, [string[]]$Arguments, [int]$TimeoutSec, [string]$LogPath)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $script:Blender
    $psi.Arguments = ConvertTo-ArgString $Arguments
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $psi.EnvironmentVariables['AVATAR_PIPELINE_HOME'] = $script:HomeDir
    if ($Arguments -contains '--factory-startup') {
        foreach ($kind in @('CONFIG', 'EXTENSIONS')) {
            $dir = Join-Path $script:HomeDir $kind
            $psi.EnvironmentVariables['BLENDER_USER_' + $kind] = [IO.Directory]::CreateDirectory($dir).FullName
        }
    }

    Write-Host ("  > {0}" -f $Label) -ForegroundColor Cyan
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = [System.Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    $timedOut = -not $proc.WaitForExit($TimeoutSec * 1000)
    if ($timedOut) {
        try { $proc.Kill() } catch { }
    }
    $proc.WaitForExit()
    $sw.Stop()
    $stdout = $outTask.Result
    $stderr = $errTask.Result

    $dir = Split-Path $LogPath -Parent
    if (-not (Test-Path -LiteralPath $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $cmdLine = '"' + $script:Blender + '" ' + $psi.Arguments
    [System.IO.File]::WriteAllText($LogPath, ($cmdLine + "`r`n`r`n" + $stdout + "`r`n--- stderr ---`r`n" + $stderr), $utf8)

    $done = $null
    $errorText = $null
    foreach ($line in ($stdout -split "`r?`n")) {
        $t = $line.Trim()
        if ($t.StartsWith($SentinelDone)) {
            try { $done = $t.Substring($SentinelDone.Length) | ConvertFrom-Json }
            catch { $errorText = "DONE sentinel had invalid JSON: $($_.Exception.Message)" }
        }
        elseif ($t.StartsWith($SentinelError)) {
            $errorText = $t.Substring($SentinelError.Length).Trim()
        }
    }
    $exitCode = $null
    if (-not $timedOut) { $exitCode = $proc.ExitCode }
    return [pscustomobject]@{
        Label = $Label; ExitCode = $exitCode; TimedOut = $timedOut; Done = $done
        Error = $errorText; LogPath = $LogPath; Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1)
        Stdout = $stdout
    }
}

function Add-Check([string]$Name, [bool]$Ok, [string]$Detail = '') {
    $script:Checks.Add([pscustomobject]@{ Name = $Name; Ok = $Ok; Detail = $Detail })
    $tag = 'FAIL'; $color = 'Red'
    if ($Ok) { $tag = 'PASS'; $color = 'Green' }
    $suffix = ''
    if ($Detail) {
        $short = $Detail
        if ($short.Length -gt 220) { $short = $short.Substring(0, 220) + '...' }
        $suffix = " - $short"
    }
    Write-Host ("    [{0}] {1}{2}" -f $tag, $Name, $suffix) -ForegroundColor $color
}

function Test-DoneSentinel($Run) {
    $ok = ($null -ne $Run.Done) -and (-not $Run.TimedOut)
    $detail = "{0}s, exit {1}" -f $Run.Seconds, $Run.ExitCode
    if ($Run.TimedOut) { $detail = "timed out after $($Run.Seconds)s; log: $($Run.LogPath)" }
    elseif (-not $ok) {
        $why = $Run.Error
        if (-not $why) { $why = "no DONE sentinel (exit $($Run.ExitCode))" }
        $detail = "$why; log: $($Run.LogPath)"
    }
    Add-Check "$($Run.Label): DONE sentinel" $ok $detail
    return $ok
}

function Format-Value($Value) {
    if ($null -eq $Value -or "$Value" -eq '') { return 'none' }
    return "$Value"
}

function Test-LogHasLine($Run, [string]$Pattern) {
    return (@($Run.Stdout -split "`r?`n" | Where-Object { $_ -match $Pattern }).Count -gt 0)
}

function Show-LogExcerpt($Run, [string]$Pattern, [int]$Max = 10) {
    $lines = @($Run.Stdout -split "`r?`n" | Where-Object { ($_ -match $Pattern) -and -not $_.Trim().StartsWith($SentinelDone) } | Select-Object -First $Max)
    foreach ($l in $lines) {
        $s = $l.Trim()
        if ($s.Length -gt 200) { $s = $s.Substring(0, 200) + '...' }
        Write-Host ("      | {0}" -f $s) -ForegroundColor DarkGray
    }
}

function Test-ExportedFbx([string]$Label, [string]$Fbx, [string]$LogDir, [string]$ExpectBones = '') {
    Add-Check "${Label}: exported FBX exists" (Test-Path -LiteralPath $Fbx) $Fbx
    if (-not (Test-Path -LiteralPath $Fbx)) { return }
    $cliArgs = @('--background', '--factory-startup', '--python', (Join-Path $SmokeDir 'verify_export.py'), '--',
        '--fbx', $Fbx, '--armature', 'SynthRig', '--expect-meshes', 'Shirt,Glasses', '--forbid-meshes', 'SynthBody')
    if ($ExpectBones) { $cliArgs += @('--expect-bones', $ExpectBones) }
    $run = Invoke-Blender "$Label re-import" $cliArgs $ProbeTimeoutSec (Join-Path $LogDir 'verify.log')
    if (-not (Test-DoneSentinel $run)) { return }
    foreach ($c in $run.Done.checks) {
        Add-Check "${Label}: $($c.name)" ([bool]$c.ok) ([string]$c.detail)
    }
}

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    return ([System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8) | ConvertFrom-Json)
}

# ---------------------------------------------------------------------------

$script:Blender = Resolve-BlenderExe $BlenderExe
if (-not $script:Blender -or -not (Test-Path -LiteralPath $script:Blender)) {
    Write-Host "No Blender found. Pass -BlenderExe or set AVATAR_PIPELINE_BLENDER_EXE." -ForegroundColor Red
    exit 1
}

$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("avatar-pipeline-smoke-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
$script:HomeDir = Join-Path $TempRoot 'home'
New-Item -ItemType Directory -Force -Path $script:HomeDir | Out-Null
$FixtureDir = Join-Path $TempRoot 'fixture'

Write-Host "Blender:  $script:Blender"
Write-Host "Temp dir: $TempRoot"
Write-Host ""

# --- fixture ----------------------------------------------------------------
Write-Host "== Synthetic avatar" -ForegroundColor Yellow
$fixtureRun = Invoke-Blender 'make_synthetic_avatar' @('--background', '--factory-startup', '--python',
    (Join-Path $SmokeDir 'make_synthetic_avatar.py'), '--', '--out-dir', $FixtureDir) $ProbeTimeoutSec (Join-Path $FixtureDir 'make.log')
$fixtureOk = Test-DoneSentinel $fixtureRun
$BaseBlend = Join-Path $FixtureDir 'base.blend'
$OutfitFbx = Join-Path $FixtureDir 'outfit.fbx'
$BuriedFbx = Join-Path $FixtureDir 'buried.fbx'
Add-Check 'fixture files exist' ((Test-Path -LiteralPath $BaseBlend) -and (Test-Path -LiteralPath $OutfitFbx)) $FixtureDir
if (-not $fixtureOk -or -not (Test-Path -LiteralPath $BaseBlend) -or -not (Test-Path -LiteralPath $OutfitFbx)) {
    Write-Host "Fixture build failed; see $($fixtureRun.LogPath)" -ForegroundColor Red
    exit 1
}
$baseHash = (Get-FileHash -LiteralPath $BaseBlend -Algorithm SHA256).Hash

$names = @('--body-mesh', 'SynthBody', '--armature', 'SynthRig')
$firstPass = @()
if ($FactoryAddons) { $firstPass = @('--factory-startup', '--addons', $FactoryAddons) }
$passes = @(
    @{ Name = 'user-addons'; Extra = $firstPass; Probes = $true },
    @{ Name = 'factory-startup'; Extra = @('--factory-startup'); Probes = $false }
)

foreach ($pass in $passes) {
    Write-Host ""
    Write-Host ("== Pass: {0}" -f $pass.Name) -ForegroundColor Yellow
    $passDir = Join-Path $TempRoot $pass.Name
    $probeOut = Join-Path $passDir 'probes'

    # Add-on state as this launch mode sees it (decides which fit/weight path is expected).
    $envJson = Join-Path $probeOut 'environment.json'
    $envRun = Invoke-Blender "$($pass.Name) probe_environment" (@('--background') + $pass.Extra + @('--python',
        (Join-Path $ProbeDir 'probe_environment.py'), '--', '--out', $envJson)) $ProbeTimeoutSec (Join-Path $probeOut 'environment.log')
    $efitOn = $false; $rwtOn = $false
    if (Test-DoneSentinel $envRun) {
        $envReport = Read-JsonFile $envJson
        Add-Check "$($pass.Name) probe_environment: report written" ($null -ne $envReport) $envJson
        if ($envReport) {
            $efitOn = [bool]$envReport.pipeline_addons.elastic_clothing_fit
            $rwtOn = [bool]$envReport.pipeline_addons.robust_weight_transfer
            Write-Host ("    Blender {0}; Elastic Clothing Fit registered: {1}; Robust Weight Transfer registered: {2}" -f $envReport.blender_version, $efitOn, $rwtOn)
        }
    }
    $expectFit = $null
    if ($efitOn) { $expectFit = 'efit.fit' }
    $expectWeight = 'object.data_transfer (fallback)'
    if ($rwtOn) { $expectWeight = 'object.skin_weight_transfer' }

    # (a) full automatic fit
    $fullDir = Join-Path $passDir 'full'
    $fullFbx = Join-Path $fullDir 'SmokeOutfit.fbx'
    $fullArgs = @('--background') + $pass.Extra + @($BaseBlend, '--python', (Join-Path $BlenderScripts 'outfit_pipeline_cli.py'), '--',
        '--outfit-name', 'SmokeOutfit', '--fbx', $OutfitFbx, '--base-blend', $BaseBlend,
        '--out-blend', (Join-Path $fullDir 'SmokeOutfit.blend'), '--out-fbx', $fullFbx) + $names
    if (-not $pass.Probes) { $fullArgs += '--no-previews' }
    $fullRun = Invoke-Blender "$($pass.Name) full pipeline" $fullArgs $PipelineTimeoutSec (Join-Path $fullDir 'pipeline.log')
    if (Test-DoneSentinel $fullRun) {
        $d = $fullRun.Done
        Add-Check "$($pass.Name) full: shared FBX re-import verdict" ($d.export_verified -eq $true)
        $offset = @($d.alignment.median_offset)
        $measured = @($d.alignment.mesh_deltas_m.Shirt)
        $alignedOnce = $offset.Count -eq 3 -and $measured.Count -eq 3 -and
            [math]::Abs($offset[2] + 0.03) -lt 0.0001 -and
            [math]::Abs($measured[2] - $offset[2]) -lt 0.0001
        Add-Check "$($pass.Name) full: parented Shirt moved once" $alignedOnce ("reported {0}; measured {1}" -f ($offset -join ','), ($measured -join ','))
        $validStats = @($d.fit_to_body_report | Where-Object { $_.avg_displacement_mm -gt $_.max_displacement_mm }).Count -eq 0
        Add-Check "$($pass.Name) full: displacement average bounded by max" $validStats
        if ($efitOn) {
            Add-Check "$($pass.Name) full: lost shape key is named" (Test-LogHasLine $fullRun 'WARN: Elastic Clothing Fit removed shape keys from Shirt: Loose')
        }
        Write-Host ("    fit_operator={0}; weight_operator={1}" -f (Format-Value $d.fit_operator), (Format-Value $d.weight_operator))
        Show-LogExcerpt $fullRun 'WARN:|efit\.fit pass|RWT OK|RWT failed|data_transfer|nearest-bone|align_to_avatar:|weight_transfer summary|fit_to_body:'
        Add-Check "$($pass.Name) full: fit path matches add-ons" ($d.fit_operator -eq $expectFit) ("expected {0}, got {1}" -f (Format-Value $expectFit), (Format-Value $d.fit_operator))
        Add-Check "$($pass.Name) full: weight path matches add-ons" ($d.weight_operator -eq $expectWeight) ("expected {0}, got {1}" -f (Format-Value $expectWeight), (Format-Value $d.weight_operator))
        if (-not $efitOn) {
            Add-Check "$($pass.Name) full: WARN for missing Elastic Clothing Fit" (Test-LogHasLine $fullRun '^\[AVATAR_PIPELINE\] WARN: Elastic Clothing Fit') ''
        }
        if (-not $rwtOn) {
            Add-Check "$($pass.Name) full: WARN for missing Robust Weight Transfer" (Test-LogHasLine $fullRun '^\[AVATAR_PIPELINE\] WARN: Robust Weight Transfer') ''
        }
        $props = @($d.PSObject.Properties.Name)
        $moved = ''
        if ($d.fit_moved_mm) { $moved = ($d.fit_moved_mm | ConvertTo-Json -Compress) }
        Add-Check "$($pass.Name) full: Elastic Clothing Fit movement measured" ($props -contains 'fit_unchanged') ("unchanged: {0}; moved_mm: {1}" -f (Format-Value (@($d.fit_unchanged) -join ', ')), (Format-Value $moved))
        Add-Check "$($pass.Name) full: no garment left skinned to a single bone" (($props -contains 'single_bone_meshes') -and (@($d.single_bone_meshes).Count -eq 0)) ("single-bone: " + (Format-Value (@($d.single_bone_meshes) -join ', ')))
        $aligned = @($d.warnings | Where-Object { $_ -like 'aligned to avatar via*' })
        Add-Check "$($pass.Name) full: vendor rig aligned" ($aligned.Count -gt 0) (($aligned | Select-Object -First 1) -join '')
        if ($pass.Probes) {
            Add-Check "$($pass.Name) full: previews rendered" (@($d.preview_paths).Count -gt 0) ("{0} previews, {1} contact sheets" -f @($d.preview_paths).Count, @($d.contact_sheet_paths).Count)
        } else {
            $skipped = ($null -eq $d.preview_dir) -and (@($d.preview_paths).Count -eq 0) -and
                (-not (Test-Path -LiteralPath (Join-Path $fullDir 'previews')))
            Add-Check "$($pass.Name) full: --no-previews skips all rendering" $skipped
        }
    }
    Test-ExportedFbx "$($pass.Name) full" $fullFbx $fullDir

    if ($pass.Probes) {
        # A collision must fail before Blender saves anything to the fixture base.
        $collisionArgs = @('--background', '--factory-startup', $BaseBlend, '--python',
            (Join-Path $BlenderScripts 'outfit_pipeline_cli.py'), '--',
            '--outfit-name', 'SmokeOutfit', '--fbx', $OutfitFbx, '--base-blend', $BaseBlend,
            '--out-blend', $BaseBlend, '--out-fbx', (Join-Path $fullDir 'collision.fbx')) + $names
        $collision = Invoke-Blender 'base output collision' $collisionArgs $ProbeTimeoutSec (Join-Path $fullDir 'collision.log')
        $refused = (-not $collision.TimedOut) -and ($collision.Stdout -match 'A fitting output points to the base')
        Add-Check 'output path collision refused' $refused $collision.LogPath
    }

    # (b) checkpoint graft only
    $cpDir = Join-Path $passDir 'checkpoint'
    $cpFbx = Join-Path $cpDir 'SmokeOutfit_checkpoint.fbx'
    $cpArgs = @('--background') + $pass.Extra + @($BaseBlend, '--python', (Join-Path $BlenderScripts 'checkpoint_pipeline.py'), '--',
        '--outfit-name', 'SmokeOutfit', '--fbx', $OutfitFbx, '--base-blend', $BaseBlend,
        '--checkpoint-blend', (Join-Path $cpDir 'SmokeOutfit_checkpoint.blend'), '--checkpoint-fbx', $cpFbx,
        '--checkpoint-only') + $names
    $cpRun = Invoke-Blender "$($pass.Name) checkpoint-only" $cpArgs $PipelineTimeoutSec (Join-Path $cpDir 'pipeline.log')
    if (Test-DoneSentinel $cpRun) {
        $grafted = @($cpRun.Done.checkpoint.grafted_bones)
        Write-Host ("    grafted bones: {0}" -f ($grafted -join ', '))
        Add-Check "$($pass.Name) checkpoint: vendor-only bones grafted" (($grafted -contains 'Hem_Root') -and ($grafted -contains 'Hem_Tip')) ("grafted: " + ($grafted -join ', '))
        Add-Check "$($pass.Name) checkpoint: automated pass skipped" ($null -eq $cpRun.Done.automated) ''
    }
    Test-ExportedFbx "$($pass.Name) checkpoint" $cpFbx $cpDir 'Hem_Root,Hem_Tip'

    if (-not $pass.Probes) { continue }

    # Checkpoint default mode (checkpoint + automated variant), once.
    $bothDir = Join-Path $passDir 'checkpoint-both'
    $autoFbx = Join-Path $bothDir 'SmokeOutfit-automated.fbx'
    $bothArgs = @('--background') + $pass.Extra + @($BaseBlend, '--python', (Join-Path $BlenderScripts 'checkpoint_pipeline.py'), '--',
        '--outfit-name', 'SmokeOutfit', '--fbx', $OutfitFbx, '--base-blend', $BaseBlend,
        '--checkpoint-blend', (Join-Path $bothDir 'SmokeOutfit_checkpoint.blend'),
        '--automated-blend', (Join-Path $bothDir 'SmokeOutfit-automated.blend'), '--automated-fbx', $autoFbx) + $names
    $bothRun = Invoke-Blender "$($pass.Name) checkpoint + automated" $bothArgs $PipelineTimeoutSec (Join-Path $bothDir 'pipeline.log')
    if (Test-DoneSentinel $bothRun) {
        $auto = $bothRun.Done.automated
        Add-Check "$($pass.Name) checkpoint + automated: both variants reported" (($null -ne $bothRun.Done.checkpoint) -and ($null -ne $auto)) ''
        if ($auto) {
            Add-Check "$($pass.Name) checkpoint + automated: automated FBX exists" (Test-Path -LiteralPath $autoFbx) $autoFbx
            Add-Check "$($pass.Name) checkpoint + automated: automated fit path matches add-ons" (($auto.fit_operator -eq $expectFit) -and ($auto.weight_operator -eq $expectWeight)) ("fit={0}; weights={1}" -f (Format-Value $auto.fit_operator), (Format-Value $auto.weight_operator))
        }
    }

    # (c) probes
    $probeRuns = @(
        @{ Name = 'probe_base'; Args = @($BaseBlend, '--python', (Join-Path $ProbeDir 'probe_base.py'), '--') + $names },
        @{ Name = 'probe_base_bones'; Args = @($BaseBlend, '--python', (Join-Path $ProbeDir 'probe_base_bones.py'), '--', '--armature', 'SynthRig') },
        @{ Name = 'probe_fbx_flags'; Args = @('--python', (Join-Path $ProbeDir 'probe_fbx_flags.py'), '--', '--fbx', $OutfitFbx) },
        @{ Name = 'probe_fbx_in_base'; Args = @('--python', (Join-Path $ProbeDir 'probe_fbx_in_base.py'), '--', '--base-blend', $BaseBlend, '--fbx', $OutfitFbx, '--armature', 'SynthRig') },
        @{ Name = 'probe_bone_alignment'; Args = @($BaseBlend, '--python', (Join-Path $ProbeDir 'probe_bone_alignment.py'), '--', '--fbx', $OutfitFbx) + $names }
    )
    foreach ($p in $probeRuns) {
        $outJson = Join-Path $probeOut "$($p.Name).json"
        $run = Invoke-Blender "$($pass.Name) $($p.Name)" (@('--background') + $p.Args + @('--out', $outJson)) $ProbeTimeoutSec (Join-Path $probeOut "$($p.Name).log")
        if (-not (Test-DoneSentinel $run)) { continue }
        $rep = Read-JsonFile $outJson
        Add-Check "$($p.Name): report written" ($null -ne $rep) $outJson
        if ($null -eq $rep) { continue }
        switch ($p.Name) {
            'probe_base' {
                Add-Check 'probe_base: base usable' ([bool]$rep.ok) ("issues: " + (@($rep.issues) -join '; '))
            }
            'probe_base_bones' {
                Add-Check 'probe_base_bones: 17 humanoid bones' (($rep.count -eq 17) -and (@($rep.bones) -contains 'Hips')) ("count={0}" -f $rep.count)
            }
            'probe_fbx_flags' {
                Add-Check 'probe_fbx_flags: pipeline flags import' (@($rep.ok_combos) -contains 'no_anim+no_custom+ignore+auto') ("ok: " + (@($rep.ok_combos) -join ', '))
            }
            'probe_fbx_in_base' {
                Add-Check 'probe_fbx_in_base: import works in base' ([bool]$rep.ok) ((@($rep.results) | ForEach-Object { "$($_.strategy)=$($_.status)" }) -join '; ')
            }
            'probe_bone_alignment' {
                $mz = $null
                if ($rep.median_offset) { $mz = [double]$rep.median_offset[2] }
                $okAlign = ($null -ne $mz) -and ([math]::Abs($mz + 0.03) -lt 0.002) -and (@($rep.common_bones).Count -eq 17)
                Add-Check 'probe_bone_alignment: finds the 3 cm vendor offset' $okAlign ("median_offset={0}; common={1}" -f (@($rep.median_offset) -join ','), @($rep.common_bones).Count)
            }
        }
    }
}

# Exercise the real CLI failure, including the exit code and absence of an FBX.
$rejectDir = Join-Path $TempRoot 'rejected-fit'
$rejectBlend = Join-Path $rejectDir 'Buried.blend'
$rejectFbx = Join-Path $rejectDir 'Buried.fbx'
$rejectArgs = @('--background', '--factory-startup', $BaseBlend, '--python',
    (Join-Path $BlenderScripts 'outfit_pipeline_cli.py'), '--', '--outfit-name', 'Buried',
    '--fbx', $BuriedFbx, '--base-blend', $BaseBlend, '--out-blend', $rejectBlend,
    '--out-fbx', $rejectFbx, '--no-orient-rotation', '--no-previews') + $names
$reject = Invoke-Blender 'automatic clipping rejection' $rejectArgs $PipelineTimeoutSec (Join-Path $rejectDir 'pipeline.log')
$rejected = (-not $reject.TimedOut) -and ($reject.ExitCode -ne 0) -and ($null -eq $reject.Done) -and
    ($reject.Error -match 'limit 10% per garment.*Shirt has \d+/\d+ buried vertices') -and
    (Test-Path -LiteralPath $rejectBlend) -and (-not (Test-Path -LiteralPath $rejectFbx))
Add-Check 'automatic clipping rejection: non-zero, counted, diagnostic blend and no FBX' $rejected $reject.Error

if (-not $SkipFitTools) {
    # (d) graft-flow fit tools (tools/blender/fit) on their own synthetic fixture
    Write-Host ""
    Write-Host "== Fit tools (tools/blender/fit)" -ForegroundColor Yellow
    $fitDir = Join-Path $TempRoot 'fit-tools'
    $fitArgs = @('--background', '--factory-startup', '--python', (Join-Path $SmokeDir 'fit_tools_smoke.py'), '--',
        '--blender-out', $fitDir, '--blender', $script:Blender)
    $fitRun = Invoke-Blender 'fit_tools_smoke' $fitArgs $PipelineTimeoutSec (Join-Path $fitDir 'driver.log')
    $fitLines = @($fitRun.Stdout -split "`r?`n" | Where-Object { $_ -match '^(PASS|FAIL)  ' })
    foreach ($l in $fitLines) {
        $ok = $l.StartsWith('PASS')
        $text = $l.Substring(6).Trim()
        Add-Check "fit tools: $text" $ok ''
    }
    $summary = @($fitRun.Stdout -split "`r?`n" | Where-Object { $_ -match '^fit smoke: \d+/\d+ checks passed' }) | Select-Object -Last 1
    $fitOk = (-not $fitRun.TimedOut) -and ($fitLines.Count -gt 0) -and ($null -ne $summary) -and ($summary -notmatch 'FAILED')
    $fitDetail = "$summary; log: $($fitRun.LogPath)"
    if ($fitRun.TimedOut) { $fitDetail = "timed out after $($fitRun.Seconds)s; log: $($fitRun.LogPath)" }
    Add-Check 'fit tools: smoke driver finished cleanly' $fitOk $fitDetail
}

Write-Host ""
$reviewRun = Invoke-Blender 'rest clipping and alignment fixtures' @(
    '--background', '--factory-startup', '--python-exit-code', '1', '--python',
    (Join-Path $SmokeDir 'review_fit_checks.py'), '--', $TempRoot) $ProbeTimeoutSec (Join-Path $TempRoot 'review-fit-checks.log')
[void](Test-DoneSentinel $reviewRun)

$afterHash = (Get-FileHash -LiteralPath $BaseBlend -Algorithm SHA256).Hash
Add-Check 'base .blend never modified' ($afterHash -eq $baseHash) ''

$failed = @($script:Checks | Where-Object { -not $_.Ok })
$passed = $script:Checks.Count - $failed.Count
Write-Host ""
if ($failed.Count -gt 0) {
    Write-Host ("FAILED: {0} of {1} check(s)" -f $failed.Count, $script:Checks.Count) -ForegroundColor Red
    foreach ($f in $failed) { Write-Host ("  - {0}" -f $f.Name) -ForegroundColor Red }
    Write-Host "Outputs and logs kept in $TempRoot"
    exit 1
}
Write-Host ("OK: {0} check(s) passed" -f $passed) -ForegroundColor Green
if ($KeepTemp) {
    Write-Host "Outputs kept in $TempRoot"
}
else {
    Remove-Item -LiteralPath $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
}
exit 0
