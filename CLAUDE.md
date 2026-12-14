# Working in this repo

This file is for people and Claude sessions changing the repository. See the [README](README.md)
for installation and outfit workflows.

## Read first

- `docs/dev/ARCHITECTURE.md` is the contract: layout, cross-language names (home dir,
  env vars, console sentinel, C# namespaces, menu root, args file), profile schema and
  naming rules. Change a contract name everywhere in one commit or not at all.
- `docs/playbooks/` holds the hard-won rules the tools are built around. When a fix
  teaches something new, add the rule to the right playbook.

## Hard rules

1. **Name-neutral.** Keep private names, handles, product and vendor names, machine paths,
   and real avatar IDs in your local term list. Use the architecture placeholders across
   code, docs and tests. The public creator byline in the README and canonical repository slug
   (`NexRushVr/tailorrush`) are intentional.
2. **Nothing purchased is ever committed.** No vendor meshes, textures, `.unitypackage`
   files, vendor readmes, or renders of purchased assets. `.gitignore` blocks the common
   formats; don't force-add around it.
3. **No AI attribution** in commits, PR descriptions, code or docs.
4. **Private and manual uploads.** The user publishes in the SDK Builder and handles
   VRChat's content agreement. The tools prepare the local build.
5. **No modal dialogs** in any code path batchmode, MCP or a script can reach.
6. **Port, don't redesign** proven logic without a reason written in the commit message.

## Before every commit

Enable the pre-commit guard once per clone. It checks staged file types, size, binary
detection and name patterns. Review the provenance of staged text assets yourself.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/install-git-hooks.ps1
```

The guard and `tools/dev/name_scan.py` check generic patterns (user paths, scratchpad paths,
VRChat IDs) plus your personal terms from `~/.avatar-pipeline/name_scan_terms.txt` (under
`AVATAR_PIPELINE_HOME` when that is set, or the file `AVATAR_PIPELINE_NAME_SCAN_TERMS` names).
That file stays on your machine: one regex per line, case-insensitive, `#` comments, optional
`label | regex`. Without it both say they checked generic patterns only; a line that doesn't
compile stops them with exit code 2.

Then run from the repo root and paste the results in your summary:

```powershell
python -m unittest discover -s tests -v
python tools/dev/name_scan.py
python tools/dev/reference_check.py
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/ps-syntax-check.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/unity-compile-check.ps1 -Project "<Unity avatar project>"
powershell -NoProfile -ExecutionPolicy Bypass -File tools/dev/blender-smoke-test.ps1
claude plugin validate .
```

The Unity compile check needs a project that has been opened once (it reads `Library/`)
and has the VRChat SDK installed. It never modifies the project.

## Where things go

| Change | Location |
|---|---|
| Python orchestration, profiles, runners | `tools/orchestrator/` + tests in `tests/` |
| Blender automation | `tools/blender/` (fit tools in `tools/blender/fit/`) |
| Unity editor code | `tools/unity/Editor/{Core,UI,Variants}/` + menu table in `tools/unity/README.md` |
| Purchased-avatar import | `tools/importer/` |
| MCP bridges and clients | `tools/mcp/` + tests in `tests/` |
| Skills | `skills/<name>/SKILL.md`, references beside it |
| Knowledge | `docs/playbooks/` |
| Placeholder examples | `examples/` |

Bump `version` in both `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`
when you ship a release.

Installed plugin updates pick up changes when you bump the version in both plugin manifests.
