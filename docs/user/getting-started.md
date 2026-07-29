---
slug: getting-started
title: Getting started
audience: user
routes:
  - /
  - /projects
order: 1
---

# Getting started

Studio turns recordings into transcripts, cleaned audio, and reusable voices — all on your own hardware. Upload a conversation and Studio works out who spoke when, writes down what they said, and keeps every result attached to the people in it. Nothing leaves your deployment unless an administrator connects an external provider.

## 1. Create a project

1. Open **Projects** (the home page).
2. Click **New project** and give it a name. That is all a project needs to start.

A project holds related recordings — one podcast, one case, one show. Speakers you label inside a project stay scoped to it until you link them to a workspace-wide person.

## 2. Add a recording

Two ways in:

- **Drag and drop** an audio or video file anywhere onto the project's **Media** page. For video, Studio extracts the audio in your browser by default so the much larger video never needs to be uploaded.
- **Record live** on the **Live capture** page — pick a setup (podcast, meeting, and so on), check your sources, and press record. The capture uploads into the project when you stop.

## 3. Choose your outcomes

Open the project's **Pipeline** page to set what each processing run produces:

- **Write the transcript** — the **Generate transcript** stage. On by default.
- **Find who spoke when** — the **Diarize speakers** stage. Always runs; it is the core of every pipeline.
- **Remove background music and noise** — the **Isolate vocals** stage. Off by default; turn it on for music-heavy recordings. It takes longer but diarizes a cleaner vocal stem.

You can also set the transcript language, a fixed speaker count, and overlap detection here. Defaults are sensible — skip this step entirely if you just want a transcript.

## 4. Press Process

Back on the **Media** page, click **Process** on the file (or **Process all new files** to run everything that is ready). Studio queues the pipeline and shows progress on the file card. Most recordings finish in a fraction of their runtime; isolating vocals adds time.

## 5. Land on the transcript

When processing finishes, open the file. You get:

- a **transcript** you can read and click to play,
- **speaker rails** showing who spoke when,
- the original audio, plus any cleaned stems you requested.

## What to do next

- **Name the speakers.** Studio labels them Speaker 1, Speaker 2, and so on. Rename them on the file or in the project's **Speakers** page so every later export uses real names.
- **Fix lines.** Click any segment to correct its text, timing, or speaker. See *Fixing transcripts & speakers*.
- **Export.** Use the **TXT**, **SRT**, or **JSON** buttons above the transcript to download it — SRT drops straight into subtitle tracks and video editors.

From here the rest of Studio opens up: clone a speaker's voice, edit the video, or send the result for review. Each has its own guide in this help.
