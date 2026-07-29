---
slug: cloning-a-voice
title: Cloning and using a voice
audience: user
routes:
  - /voices
  - /voice-lab
  - /speakers
order: 5
---

# Cloning and using a voice

A voice is a trained model of how someone sounds, built from their real speech in your library. Voices belong to the **workspace**, not to one project — once trained, you can use a voice anywhere.

## 1. Process a file

Any recording where the person talks works as source material. Process it normally (see *Getting started*) so Studio has clean speaker segments. More speech is better — several minutes minimum, and cleaner audio trains better voices. If the source has music or noise, run **Isolate vocals** first.

## 2. Name the person

In your project, open **People** and give the speaker a real name. If they are not yet a workspace person, use **This is them** on a suggested match or **Create global identity** — voices attach to workspace people, not to per-file speakers. Make sure the segments really are theirs; fix any misattributed segments first.

## 3. Create the voice

Open **Voice library** and click **Create voice from a person**. Pick the person, confirm the voice name, and leave **Score their clips now** ticked. Studio enrolls their clearest speech as the reference and starts grading their clips.

You can also start this from the **Speaker registry** — select the person and click **Promote to voice profile**. Both routes do the same thing.

## 4. Curate the training clips

Studio grades each clip **excellent**, **good**, **fair**, or **poor**, and you can flip any clip between **Include** and **Exclude**. (If you closed the curation window, reopen it from the profile's **Curate data…** button.)

- Keep excellent and good clips.
- Exclude clips with crosstalk, music bleed, laughter over speech, or heavy noise.
- A smaller set of clean clips beats a big set of messy ones.

You need at least **20 seconds** of included audio before training can start, and at least 3 seconds to build a reference. If the buttons stay disabled, that threshold is why.

## 5. Queue training

Click **Queue RVC training**. Training runs on your own hardware and typically takes **30–60 minutes on a GPU**. The profile shows its status; you will see it flip to ready when done. You can keep working elsewhere in Studio while it trains.

## Already have a model?

**Voice library → Import RVC model** takes an existing `.pth` weight (and optional `.index` retrieval file) and makes it a ready voice immediately — no training required.

## Using the voice

Once the profile is ready, four doors open:

- **Voice Lab** (`/voice-lab`) — the sandbox.
  - **Upload speech**: upload a recording of anyone speaking, pick the target voice, click **Convert voice**. The words and performance stay; the voice changes. Enable **Isolate vocals before conversion** for music or mixed background audio.
  - **Script**: type up to 4,096 characters, pick a **Narrator voice** to perform it, click **Generate voice**. The narrator's read is converted into the target voice — audition narrators to find one whose register is close to the target, and adjust the semitone shift if the registers differ a lot.
- **Project voice replacement** — open a media file and switch to its **Voice replacement** tab to replace a speaker's voice inside that recording and review the renders side by side.
- **Batch renders** — convert many files through the same voice in one queued run, from the project's **Batch renders** page.
- **Realtime** — speak into your microphone and hear yourself converted live. One GPU session runs at a time per worker; additional sessions queue.

## Responsible use

Every synthetic output Studio produces carries an inaudible in-band watermark and a signed disclosure identifying it as synthetic — this is built in and not optional. Two rules of your own apply on top:

- **Consent**: only clone voices you have the right to clone.
- **Disclosure**: telling listeners the audio is synthetic is required. The watermark helps verification, but it does not replace telling people.

## If something sounds off

- Muffled or warbly output usually means noisy training data — recurate and retrain.
- Wrong register (too high or low) in script mode — try a different narrator voice or shift pitch by semitones; start at 0 and audition ±12 only when registers are far apart.
- Words smeared in converted uploads with background music — enable **Isolate vocals before conversion**.
