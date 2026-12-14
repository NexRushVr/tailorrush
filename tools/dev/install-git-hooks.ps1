# SPDX-License-Identifier: GPL-3.0-or-later
<#
.SYNOPSIS
  Point this clone's git hooks at tools/dev/git-hooks (the pre-commit guard).

.DESCRIPTION
  Sets core.hooksPath for this repository only. The hooks stay versioned in the repo,
  so pulling an updated guard needs no reinstall. The pre-commit hook refuses purchased
  or binary files, oversized files and name leaks before they enter history
  (tools/dev/precommit_check.py).

.PARAMETER Uninstall
  Remove the setting again.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/install-git-hooks.ps1
#>
param([switch]$Uninstall)

$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if ($Uninstall) {
    git -C $repo config --unset core.hooksPath
    Write-Host "core.hooksPath removed; git uses .git/hooks again."
    exit 0
}
git -C $repo config core.hooksPath tools/dev/git-hooks
if ($LASTEXITCODE -ne 0) { Write-Host "Could not set core.hooksPath" -ForegroundColor Red; exit 1 }
Write-Host ("Hooks enabled for {0}: pre-commit runs tools/dev/precommit_check.py" -f $repo) -ForegroundColor Green
exit 0
