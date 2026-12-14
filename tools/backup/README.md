# Local git backups for Unity avatar projects

Keep Unity projects with purchased assets local. Git can restore a committed file from a
snapshot you took. Take a snapshot before overwriting an FBX or changing a scene. Copy a
versioned Git bundle to a separate destination to recover committed work if the project
copy is deleted.

| Script | Use |
|---|---|
| `Initialize-ProjectGit.ps1` | Once per project: repo, Unity `.gitignore`, git settings, baseline commit. Safe to re-run. |
| `Backup-AvatarProjects.ps1` | Daily: snapshot every changed project under the projects root, optionally write versioned Git bundles to a second disk. |

Both need Git for Windows on `PATH` and run in Windows PowerShell 5.1. The projects root comes
from `-Root`, else env `AVATAR_PIPELINE_PROJECTS_ROOT`, else the active profile's
`unity_projects_root` (`<AVATAR_PIPELINE_HOME or %USERPROFILE%\.avatar-pipeline>\active_profile`
names the profile). Both scripts are self-contained, so each can be copied and scheduled on its own.

## One-time setup

```powershell
# Every Unity project directly under the projects root
powershell -NoProfile -ExecutionPolicy Bypass -File tools\backup\Initialize-ProjectGit.ps1 -Root D:\VRChatProjects

# Or specific projects
powershell -NoProfile -ExecutionPolicy Bypass -File tools\backup\Initialize-ProjectGit.ps1 -Path D:\VRChatProjects\MyAvatar
```

For each project it:

- refuses when the repository already has a remote (`-AllowRemote` overrides, only for projects
  with nothing purchased in them)
- runs `git init` when needed and sets `core.longpaths=true` (package paths get deeper than
  260 characters) and `core.autocrlf=false` (git must never rewrite line endings in Unity assets)
- writes a Unity `.gitignore`, or appends the rules an existing one lacks
- untracks `Library/`, `Temp/`, `Logs/`, `obj/`, `UserSettings/` or `Build*/` when an earlier
  commit picked them up by mistake (index only; the files stay on disk)
- commits everything pending ("Baseline backup <date>", or `-Message`)
- skips projects Unity has open (`-IncludeOpen` overrides) and folders without `Assets\` and
  `ProjectSettings\`

The avatar importer (`tools\importer`) runs it for every project it creates. The last line is
`[AVATAR_PIPELINE] DONE <json>`; the exit code is 1 when any project was refused or failed.

### What a snapshot contains

Committed: `Assets/`, `ProjectSettings/`, `Packages/manifest.json` and `vpm-manifest.json`, the
`.gitignore`, and any package folders included by the project's Git rules.
Credential-bearing paths (such as `.env`, `.npmrc` and `.mcp.json`) are excluded from
automatic snapshots. The scripts refuse to proceed when those paths are tracked. Bundles
also check reachable history for those paths. Review the files you intend to snapshot.

Ignored, because Unity or a build regenerates them:

| Rule | Why |
|---|---|
| `/[Ll]ibrary/`, `/[Tt]emp/`, `/[Oo]bj/`, `/[Ll]ogs/`, `/[Uu]ser[Ss]ettings/`, `/[Bb]uild*/`, `/[Mm]emoryCaptures/`, `/[Rr]ecordings/` | Caches and output. Anchored with a leading `/` on purpose: an unanchored `Library/` also hides nested folders named Library, and some packages keep real source code in one. The script warns when an existing `.gitignore` has such a rule. |
| `/Packages/com.vrcfury.temp/`, `/Assets/ZZZ_GeneratedAssets/` | VRCFury build output and NDMF manual-bake output. |
| `*.unitypackage` | Installers, not assets. Keep your original downloads. |
| IDE, solution and OS files | Noise. |

Projects created from the VCC template also carry `Packages/.gitignore`, which ignores the
installed VPM package folders; VCC/ALCOM (or the importer with the recipe) restores them from
`vpm-manifest.json`. The side effect: edits you make inside a package, such as changed default
parameter values, are not in any snapshot. Force-add those files (`git add -f <file>`) after
each change, or delete `Packages/.gitignore` to snapshot packages completely. A package upgrade
overwrites such edits either way, so re-apply them after upgrading.

## Daily snapshot

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\backup\Backup-AvatarProjects.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tools\backup\Backup-AvatarProjects.ps1 -Root D:\VRChatProjects -BundleRoot E:\AvatarBackups -LogFile D:\VRChatProjects\backup.log
```

For every direct subfolder of the root that is a git repository it commits
`backup <yyyy-MM-dd HH:mm>` when something changed, and nothing when nothing did (no empty
commits). It refuses repositories with a remote and skips projects Unity has open, then prints
a line per project, lists Unity projects that are not repositories yet, and ends with a summary
and `[AVATAR_PIPELINE] DONE <json>`.

| Parameter | Effect |
|---|---|
| `-Root <folder>` | Projects root for this run. |
| `-BundleRoot <folder>` | After committing, write a Git bundle under `<folder>\<Project>\<dated-version>\project.bundle`. Must be outside the projects root. |
| `-LogFile <file>` | Also append every line, timestamped, to this file (UTF-8). |
| `-IncludeOpen` | Snapshot projects even while Unity has them open. |
| `-AllowRemote` | Snapshot repositories that have a remote (only for projects with nothing purchased). |
| `-NoSentinel` | Leave out the `[AVATAR_PIPELINE] DONE` line. |

Exit code 0: every repository was snapshotted, or skipped because Unity had it open.
Exit code 1: a repository failed, was refused because of a remote, or its backup bundle failed.

Each run creates a new bundle with the commits reachable from the project's refs and HEAD.
Earlier versions stay available. The bundle only contains committed files and their history.
Use a local or external disk to keep purchased assets out of cloud sync.

## Commit before risky operations

```powershell
git -C D:\VRChatProjects\MyAvatar add -A
git -C D:\VRChatProjects\MyAvatar commit -m "before re-exporting the body FBX"
```

Or `Initialize-ProjectGit.ps1 -Path D:\VRChatProjects\MyAvatar -Message "before re-exporting the body FBX"`,
which also enforces the no-remote rule.

## Restore recipes

**Close Unity first**, or at least leave the project alone: the editor can re-save files in the
middle of a restore. When you reopen it, Unity reimports what changed, and VRCFury/NDMF rebuild
on the next play or build as usual. Run the commands inside the project folder, or add
`-C <project>` after `git`.

**What changed since the last snapshot?**

```powershell
git status
git diff --stat
```

**Restore a known set of changed files from the last snapshot.**

Use `git status --short` and `git diff` to inspect changes. Save any work you want to keep,
then restore the specific tracked files you have reviewed. Review new paths separately
before removing any temporary outputs. An untracked file may have been created by another
process during the run.

**Get one file back, for example an overwritten FBX**

```powershell
git log --oneline -- "Assets/ExampleBase/Models/ExampleBase.fbx"    # snapshots that changed it, newest first
git restore --source <hash> -- "Assets/ExampleBase/Models/ExampleBase.fbx"
```

Pick the last snapshot *before* the damage. Restore the `.fbx` only; leave its `.meta` alone
unless that changed too, because the `.meta` carries the GUID every prefab and scene reference
uses, plus the import settings. If the bone set differs between the two versions, the scene's
renderers may need their bone bindings repaired after Unity reimports.

**Roll back one folder**

```powershell
git restore --source <hash> -- "Assets/ExampleOutfit"
```

Files outside that snapshot can be removed by this restore if they are tracked in the target
folder. Review the folder diff first. Untracked files require separate review.

**Roll the whole project back**

```powershell
git log --oneline
git branch before-rollback     # keep a pointer to the newer snapshots
git reset --hard <hash>
```

Changed your mind: `git reset --hard before-rollback`.

**Undo a batch tool that damaged many projects**

Find, per project, the last snapshot from before the batch ran and restore the affected paths
from it:

```powershell
$before = '2026-01-01 12:00'    # dummy value; replace with the batch start time
Get-ChildItem D:\VRChatProjects -Directory | Where-Object { Test-Path (Join-Path $_.FullName '.git') } | ForEach-Object {
    $hash = git -C $_.FullName rev-list -1 --before="$before" HEAD
    if ($hash) { git -C $_.FullName restore --source $hash -- "Assets/ExampleOutfit" }
}
```

If the tool made its own commits with a recognisable subject, `git log --invert-grep --grep="^<subject>"`
lists the commits that are not from it. Fix the tool, then re-run it on the restored projects.

**Restore a project from a dated bundle**

Pick a completed bundle and clone it to a new folder. Remove the clone's automatic
`origin` entry so future snapshots can run under the local-only policy.

```powershell
git clone "E:\AvatarBackups\MyAvatar\<dated-version>\project.bundle" "D:\VRChatProjects\MyAvatar-restored"
git -C "D:\VRChatProjects\MyAvatar-restored" remote remove origin
```

Unity rebuilds its Library on first open. Add the restored project to VCC or ALCOM and
let it restore the ignored VPM packages from the project's manifest.

## Schedule it with Task Scheduler

A plugin install lives in a versioned folder that changes on every update, so copy the script to
a stable place first, for example the projects root itself (the backup only looks at folders
there, so the file is ignored). Copy it again after updating.

```powershell
Copy-Item tools\backup\Backup-AvatarProjects.ps1 D:\VRChatProjects\
```

Then create a daily task for your user (placeholders: task name, time, paths):

```powershell
schtasks /Create /TN "Avatar project backup" /SC DAILY /ST 03:00 /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File D:\VRChatProjects\Backup-AvatarProjects.ps1 -Root D:\VRChatProjects -LogFile D:\VRChatProjects\backup.log"
```

- With no `/RU`, the task runs as you and only while you are logged on, which is what git needs
  (your git settings, no stored password).
- `/TR` is limited to 261 characters. Paths with spaces need escaped quotes inside it
  (`-File \"D:\My Projects\Backup-AvatarProjects.ps1\"`), which eats into that limit; the
  PowerShell form below has no limit.
- Pick a time you are not working: projects open in Unity are skipped.

```powershell
schtasks /Run   /TN "Avatar project backup"                  # run it now
schtasks /Query /TN "Avatar project backup" /V /FO LIST      # "Last Result: 0" is success, 1 means read the log
schtasks /Delete /TN "Avatar project backup" /F              # remove it
```

`schtasks` cannot ask for a missed run (PC off at 03:00) to start as soon as possible. The
ScheduledTasks cmdlets can:

```powershell
$action   = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "D:\VRChatProjects\Backup-AvatarProjects.ps1" -Root "D:\VRChatProjects" -LogFile "D:\VRChatProjects\backup.log"'
$trigger  = New-ScheduledTaskTrigger -Daily -At 3am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 4)
Register-ScheduledTask -TaskName 'Avatar project backup' -Action $action -Trigger $trigger -Settings $settings
```

## Housekeeping

- History grows with every snapshot of a changed texture or FBX, and git cannot diff binaries
  well. Check a project with `git count-objects -vH` (`size-pack`) and budget disk space; a
  large collection of avatar projects can reach tens of gigabytes.
- To start a separate project, restore a dated bundle into a new folder and keep the
  original project history and earlier bundles available.
- A crash can leave `.git\index.lock` behind, and then `add` and `commit` fail. Make sure no git
  command is running in that project, then delete the file.

## Rules

- Never add a remote to a project with purchased assets, and never push one. Both scripts refuse
  such repositories.
- Keep commit messages plain.
- Never copy a project, a snapshot or a Git bundle into this repository.
