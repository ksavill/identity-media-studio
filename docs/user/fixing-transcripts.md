---
slug: fixing-transcripts
title: Fixing transcripts & speakers
audience: user
routes:
  - /media
order: 4
---

# Fixing transcripts & speakers

Open a processed file and you get the segment editor: one rail per speaker, blocks for everything they said, and the transcript below. Automatic results are good, not perfect — this is where you make them right.

## The basics

- **Select** — click a block. Its text and details appear in the panel below the rails.
- **Change who said it** — drag the block to another speaker's rail. The words stay; the attribution changes.
- **Fix timing** — drag either edge of the block to move its start or end. Play it back to check the boundary sits between words, not on them.
- **Fix the words** — edit the text in the panel below. Click into the transcript at any point to jump playback there.
- **Split and merge** — put the playhead where one voice hands over to another and press **S** to split; press **M** to merge a block with the next block from the same speaker.

## Keyboard shortcuts

Keyboard editing is faster once segments are roughly right. Shortcuts are ignored while you are typing in a text field.

| Key | Action |
| --- | --- |
| **Space** | Play / pause |
| **S** | Split selected at playhead |
| **M** | Merge with next same-speaker segment |
| **A** | Add segment at playhead |
| **E** | Audition the selected segment |
| **Del / Backspace** | Delete selected |
| **Esc** | Clear selection |
| **← / →** | Nudge start ±50 ms (Shift: 10 ms, Alt: nudge end) |
| **1–9** | Assign speaker N to selected |
| **+ / − / 0** | Zoom rails in / out / fit |
| **Scroll over timeline** | Zoom rails at cursor |
| **Ctrl+Z / Ctrl+Y** | Undo / redo (redo also Ctrl+Shift+Z) |
| **Ctrl+S** | Save revision |

Tip: **E** (audition) plays just the selected segment — the fastest way to confirm a speaker assignment without hunting for the spot.

## Naming speakers

Rename Speaker 1, Speaker 2, and so on as soon as you know who they are — exports, voice work, and search all use these names. Renaming here updates the project speaker; to connect the person across projects, link them in the **Speaker registry**.

## Revisions: your safety net

Every save (**Ctrl+S** or the save button) creates a **revision** — a snapshot of the segments and text at that moment. Revisions never overwrite each other.

- The **Segments & revisions** section lists every revision with its timestamp.
- Click **Restore** on any revision to go back to it. Restoring creates a new revision, so nothing is lost — you can restore forward again.
- Exports and downstream work always use the current revision, so save before exporting.

## The QA panel

The QA panel lists things worth checking so you do not have to reread everything:

- segments where transcription confidence is low (probable misheard words),
- segments where diarization confidence is low (possibly the wrong speaker),
- overlapping speech that was preserved as evidence,
- unusually short or long segments.

Click an item to jump straight to it. Working through the QA list top to bottom is usually the quickest route to a clean transcript.

## When you are done

Export **TXT**, **SRT**, or **JSON** from the buttons above the transcript. If this recording's speakers matter beyond the file, continue in *People, voices, and projects* — and if you want to reuse a speaker's voice, see *Cloning and using a voice*.
