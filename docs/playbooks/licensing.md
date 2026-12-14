# Licensing

This is practical guidance from doing the work, not legal advice. Avatar and outfit licenses
vary per product and change over time, so the only reliable habit is reading each one and
writing down what it says. The rules below cover the default posture, what can and cannot be
shared or reused, and how to tell reusable shader
assets from vendor art.

## Default posture

**Upload only when the asset's terms allow the intended use.**
Choose **Private** for test avatars. Check any additional conditions for public uploads.

**Record the terms for each purchase.**
Log the conditions for editing, private and public uploads, commercial use, reuse on other
avatars, credit, commissioned edits and file sharing. Keep the note with your local project.
Check for AI-use clauses before sending renders or other files to an AI service. If the
terms forbid it, give the agent only reports that contain no restricted material.

**Commercial use is a separate axis.**
Some assets are personal-use unless you buy a commercial tier. If you ever sell an avatar, re-check
every part.

## What you can and cannot share

**Never redistribute purchased meshes, textures, packages or readmes.**
Share what you built instead: profiles, recipes, scripts, settings and notes with placeholder names.
Anyone using a shared recipe supplies their own licensed copy of each asset.

**Renders of purchased assets stay out of shared repos.**
Keep review sheets in your private project folders.

**Buying an avatar doesn't license the third-party assets inside it.**
Vendors can include third-party matcaps and normal maps under a separate licence. Verify
the terms of those assets before reusing them.

**Reuse textures across avatars only when both licenses allow it and you own both.**
Avatars built on the same purchased head share its UV layout, so painted features can technically
be transplanted between them. That is still a use of parts on another avatar and needs both
licenses to allow it.

**A free download is not a redistribution right.**
Check the terms of any free art pack. Poiyomi Toon is MIT-licensed. VRCFury uses a custom
source-available licence. Install it from its official listing and keep its code separate
from redistributed project files.

## Reusing shader assets and settings

**Resolve texture GUIDs through `.meta` files before reusing a material setup.**
The GUID tells you whether a texture ships inside the shader package or is a vendor's own asset.

**Check the terms for the file and the intended use.**
A package path or GUID identifies where a file came from. Check the license before using it
locally or sharing the source. Preserve the original notices when redistributing material
covered by Poiyomi Toon's MIT license.

**Generate original ramps and matcaps where possible.**
Check the terms of every source input before reusing or sharing it, including vendor ramps,
matcaps and shader-bundled textures.

**Reimplement the technique; don't copy the artwork.**
Studying how a purchased material achieves a look (blend modes, strengths, which features are on)
and rebuilding it with your own or shader-bundled textures is how this pipeline treats reference
materials.

**Check vendor textures for hidden marks before enabling emission.**
Vendor textures can hide watermark logos in channels that start glowing under emission.

## Provenance

**Buy from the creator's current storefront.**
Store policy changes move products between platforms and old links die, so follow where the
creator currently points. Rip and leak sites show up in searches for exactly these products; never
source from them. Some creators also treat price-splitting group buys as leaking.

**Assets ported from other games or virtual worlds may not be usable in VRChat under any terms.**
Check before building on anything that wasn't made and sold for this platform.

**Generator licenses vary.**
Check both the model and output terms for the intended use, including generation,
editing and platform uploads. AI generation is a roadmap topic.
Anyone using your shared setup imports their own licensed copy.
