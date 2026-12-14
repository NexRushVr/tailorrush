# Code provenance

TailorRush source carries GPL-3.0-or-later. External packages are installed separately
and retain their own licenses.

| TailorRush code | Upstream reference | Licence | Relationship |
|---|---|---|---|
| [Elastic fit proxy replacements](../../tools/blender/outfit_pipeline.py) | Elastic Clothing Fit 1.0.6 | GPL-3.0-or-later | The cloth proxy is adapted from upstream's _efit_create_proxy (Copyright (C) 2026 .Staples.) and modified for scripted Blender contexts. The hull builder rewrites _efit_create_hull_proxy and retains its hull and cleanup approach. |
| [Colorway sheet resting-state preview](../../tools/unity/Editor/Variants/ColorwaySheet.cs) | VRCFury, ToggleBuilder and RestingStateService | VRCFury's custom source-available licence | A local implementation reads the installed package's serialized fields and applies supported rest-state actions on temporary copies. |
| [PhysBone snapshot JSON parser](../../tools/unity/Editor/Core/PhysBoneSnapshot.cs) | MiniJSON conventions | MIT (upstream reference only) | TailorRush implements its own parser and serializer. |
| [TailorRush Blender bridge](../../tools/mcp/blender_lab_bridge.py) | Blender Lab MCP add-on | See the installed add-on's manifest | The bridge implements the add-on's wire protocol. |

Keep original notices and record the upstream version, modifications and licence when adapting code.
