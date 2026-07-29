---
slug: glossary
title: Glossary
audience: user
routes:
  - '*'
order: 3
---

# Glossary

Plain definitions for the terms you will meet in Studio, in alphabetical order.

**C2PA / Content Credentials.** An open standard for signing media so anyone can verify where it came from and how it was made. Studio embeds Content Credentials in rendered outputs, so a downloaded file carries a tamper-evident record of its origin.

**Diarization.** Working out *who spoke when*. Diarization splits a recording into speaker segments — it does not know names or words, only that the same voice spoke here and there. It is the required core of every processing run.

**Diarization confidence vs transcription confidence.** Two different scores. Diarization confidence says how sure Studio is that a segment belongs to that speaker. Transcription confidence says how sure it is about the words. A segment can have the right speaker and shaky words, or perfect words on the wrong speaker — check both when reviewing.

**EDL.** Edit Decision List (CMX 3600) — a plain-text exchange format that describes cuts. Export an EDL from the video editor to hand your edit to another editing system, or import one to bring an edit in. Found under Advanced.

**Embedding.** A numeric fingerprint of a voice or face that lets Studio compare two samples for similarity. Embeddings from different models are never compared with each other, and a voice embedding is never compared with a face embedding.

**FCPXML.** Final Cut Pro's richer exchange format. Studio imports and exports FCPXML 1.10, including relink mappings for offline media. Found under Advanced.

**Forced alignment.** An extra pass after transcription that pins each word to its exact moment in the audio. Turn on **Refine word timing acoustically** when you need precise word-level seeking or tight captions. Adds processing time.

**HLS.** HTTP Live Streaming — the format Studio uses to stream long media to your browser in small chunks, so playback starts quickly and seeking is fast.

**Isolate vocals / separation.** Splitting a recording into a vocal stem and an instrumental stem. Useful before diarizing music-heavy recordings, and before converting voices in mixed audio.

**LUFS / loudness presets.** LUFS measures perceived loudness. Studio's normalize presets target the common delivery standards: Podcast (−19 LUFS mono / −16 stereo), Streaming (−14), Broadcast (−23), and Dialogue (−18). Pick the preset matching where the audio will play.

**Narrator (carrier) voice.** The neutral voice that performs your script first when generating speech in Voice Lab. The narrator's performance is then converted into the target voice — so the narrator sets pacing and intonation, the target voice profile sets the sound.

**Observation.** A single piece of evidence about a person: a speaker segment in a recording, a face in a photo, a face track in a video. Observations are linked to a person record only after you confirm them or a configured automatic match links them.

**Preflight.** The technical checks Studio runs before queuing a render — frame rates align, sources exist, the timeline is valid. A render only starts once preflight passes.

**Proxy.** A smaller, streamable copy of your media used for playback and review. Proxies never replace the archived original.

**Reference set.** The confirmed, trusted examples of a person — the clips and faces you have vouched for, as opposed to unreviewed observations. References drive matching and training.

**Render.** Producing a finished output file from a saved state — a video from a timeline revision, a converted voice from a recording. Renders always come from an explicit, immutable input, so the same render can be reproduced later.

**Revision.** A saved snapshot. Transcripts and timelines both use revisions: saving creates one, and you can restore any earlier revision without losing the ones after it. Renders and exports are tied to a specific revision.

**RVC / voice conversion.** Retrieval-based Voice Conversion — the technique Studio uses to make existing speech sound like a trained voice. It converts *how the voice sounds*, keeping the original words, timing, and performance.

**Semitone / pitch shift.** A semitone is one piano-key step. When converting between voices with very different registers, shifting pitch by semitones (commonly ±12, a full octave) helps the output sit naturally. Start at 0; smaller shifts usually sound more natural.

**Transcription (ASR).** Automatic Speech Recognition — turning speech into text. In Studio, transcription runs after diarization so every line of text is attached to a speaker segment.

**Voice profile.** A trained voice model built from a person's speech, stored in the Voice library. Once its training finishes, it can be applied to uploads, scripts, project media, batch renders, and realtime conversion.

**Watermark / synthetic-audio disclosure.** Every synthetic voice output Studio produces carries an inaudible in-band watermark and a signed disclosure recording that it is synthetic. The watermark is Studio-native and machine-detectable; the disclosure travels with the output. Telling listeners the audio is synthetic is required.
