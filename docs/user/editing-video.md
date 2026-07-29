---
slug: editing-video
title: Editing video
audience: user
routes:
  - /editor
order: 6
---

# Editing video

Studio's video editor is a browser timeline with server-side rendering. You cut in the browser; Studio renders the finished file on your own hardware, with full provenance attached.

## Sequences and revisions

A **sequence** is a timeline: video, audio, caption, and annotation tracks at a fixed frame rate. You edit a working copy, and clicking **Save revision** creates an immutable snapshot. Revisions never change after saving.

Two consequences worth knowing:

- **Renders come from saved revisions**, not from unsaved work. If the render button seems to ignore your latest change, save first.
- If someone else saved a newer revision while you were editing, your save is rejected as a conflict rather than silently overwriting their work. Reload, review, and reapply.

You can compare any two revisions to see exactly which clips, captions, chapters, and effects changed.

## The cut verbs, in plain terms

- **Split at playhead** — cut a clip in two where the playhead sits. Nothing moves; you just gain an edit point.
- **Remove keeping the gap (lift)** — take material out and leave silence/black in its place. Everything after it stays where it was. Use it when timing to music or other tracks must not shift.
- **Remove closing the gap (extract / ripple delete)** — take material out and slide everything after it left to close the hole. Use it to tighten a conversation.
- **Trim** — drag a clip's edge to adjust where it starts or ends.
- **Roll** — move the cut point between two adjacent clips: one gets longer, the other shorter, total length unchanged.
- **Slip** — keep a clip's position and length, but change *which part of the source* plays inside it.
- **Slide** — move a clip earlier or later while its neighbors adjust around it, total length unchanged.

Clips also carry gain, fades, enabled state, and effects (transform, crop, opacity, blur, pixelation, titles, volume, pan, speech mute). Mark a range and lift or extract it in one move.

## Captions and chapters

- **Captions** live on their own track. At render time choose how they are delivered: **burned in** (drawn onto the picture), **sidecar** (a separate WebVTT file), or **none**.
- **Chapters** are named markers that structure long content. They export with the render and can also scope a render — deliver a single chapter without cutting the timeline.

## Rendering and downloading

1. Save your revision.
2. Pick a **delivery preset** — output size and format for where the video is going. Hover a preset for its description.
3. Pick the caption mode.
4. Click **Render current revision**. Studio runs preflight checks (frame rates, sources, timeline validity) and queues the render.

The render records what produced it — revision, sources, settings — and embeds Content Credentials, so the output is verifiable later. When it finishes, stream it in the program monitor or download it.

The program monitor only ever shows a render that matches the current revision; a stale render is never presented as your current edit.

## Working with other editing systems

Under **Advanced**, Studio speaks the standard interchange formats:

- **EDL** (CMX 3600) import and export — simple cut lists for broad compatibility.
- **FCPXML** (1.10) import and export, with relink mappings for offline media.

Imports land as a new revision, so bringing in an external edit never destroys what you had.
