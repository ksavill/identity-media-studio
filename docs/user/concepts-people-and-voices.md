---
slug: concepts-people-and-voices
title: People, voices, and projects
audience: user
routes:
  - /identities
  - /speakers
  - /projects
order: 2
---

# People, voices, and projects

Studio keeps three ideas separate on purpose: *who spoke in this file*, *who this person is everywhere*, and *a voice you can reuse*. Once you know which is which, every page makes sense.

## Project speakers: who spoke in this file

When Studio processes a recording it finds voices and labels them Speaker 1, Speaker 2, and so on. Rename them and you have **project speakers** — labels that belong to this project. "Host" in your podcast project and "Host" in your meetings project are different records until you link them.

Manage them on the project's **Speakers** page. This is where you rename, merge duplicates from the same project, and see which files each speaker appears in.

## Global speakers and identities: who this person is everywhere

A **global speaker** (also called an **identity**) is the workspace-wide record for a person. It links the same voice — and the same face — across every project, so evidence accumulates in one place instead of fragmenting per file.

- **Evidence** (also called **observations**) is what supports the record: speaker segments from recordings, faces found in photos, face tracks from video. An observation belongs to a person only after you confirm it or an automatic match you configured links it.
- **References** are the confirmed, trusted examples of a person — promoted from observations without destroying them.

**The merge rule:** Merging B into A keeps A and retires B — all of B's evidence moves to A. Merges are recorded decisions, so a wrong merge can be corrected later without losing history.

## Voices: a model you can reuse

A **voice** (voice profile) is a trained model built from a person's speech. Once trained, you can apply it to other audio: convert an uploaded recording, generate speech from a script, replace a voice inside a project's media, or use it live. Voices live in the **Voice library**, and *Cloning and using a voice* walks through creating one.

A voice is not the person record — it is a product built *from* the person's evidence. Deleting a voice does not touch the speaker or identity behind it.

## Two registries, and when to use each

Today, people appear on two workspace pages:

- **Speaker registry** (`/speakers`) — the audio view. Use it for voice work: reviewing a speaker's clips, merging duplicate speakers, and **Promote to voice profile**.
- **Identity registry** (`/identities`) — the cross-modal view. Use it when a person spans photos, video face tracks, and voice: reviewing unassigned observations in the **Review queue**, managing references, and exporting a person's full evidence record.

Both show the same underlying people. If you only ever work with audio, the Speaker registry is enough.

## How projects fit in

Projects scope your working material: media files, project speakers, pipeline defaults, and renders. People and voices sit above projects — link a project speaker to a global person and everything that speaker said becomes part of that person's record, in every project where the link exists.

A practical flow:

1. Process files in a project and name the project speakers.
2. Link recurring people to a global speaker/identity (or promote a project speaker to one).
3. Train a voice from the person's accumulated evidence.
4. Use that voice in any project.
