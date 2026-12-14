# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Parse every PowerShell script in the repo and report syntax errors.

.DESCRIPTION
  Uses the Windows PowerShell 5.1 parser, which is the version the tools target.
  Nothing is executed. Exit code 1 when any script fails to parse.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File tools/dev/ps-syntax-check.ps1
#>
param(
    [string]$Root = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent)
)

$failed = 0
if (Test-Path -LiteralPath (Join-Path $Root '.git')) {
    $listed = @(git -C $Root -c core.quotepath=false ls-files --cached --others --exclude-standard -- '*.ps1' '*.psm1')
    if ($LASTEXITCODE -ne 0) { exit 1 }
    $files = @($listed | Sort-Object -Unique | ForEach-Object { Join-Path $Root $_ })
} else {
    $files = @(Get-ChildItem -LiteralPath $Root -Recurse -File |
        Where-Object { $_.Extension -in ".ps1", ".psm1" } |
        ForEach-Object { $_.FullName })
}

foreach ($f in $files) {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        $failed++
        foreach ($e in $errors) {
            Write-Host ("{0}:{1}: {2}" -f $f, $e.Extent.StartLineNumber, $e.Message) -ForegroundColor Red
        }
    }
}

if ($failed) {
    Write-Host ("FAILED: {0} of {1} script(s) have syntax errors" -f $failed, $files.Count) -ForegroundColor Red
    exit 1
}
Write-Host ("OK: {0} script(s) parsed" -f $files.Count) -ForegroundColor Green
exit 0
