---
slug: review-and-sharing
title: Reviewing & sharing
audience: user
routes:
  - /reviews
  - /notifications
order: 7
---

# Reviewing & sharing

When work needs a second pair of eyes — a transcript before publication, a synthetic render before delivery — Studio tracks the review instead of leaving it to chat threads.

## Review tasks

A review task attaches to the thing being reviewed: a project, a media file, a timeline revision, a photo region, even an exact frame range. Each task moves through states:

**draft → needs review → reviewed → published**

with reject loops built in:

- From **needs review**, a reviewer can send it back to **draft** or mark it **rejected**.
- **Rejected** work returns to **draft** (or straight back to **needs review** once fixed).
- **Reviewed** work can be **published**, or bounced back to **needs review** if something surfaces late.
- Even **published** work can be reopened to **needs review**.

Every state change is attributed and kept, so you can always see who approved what, and when. Review activity never blocks rendering — you can keep producing output while discussion continues.

## Assigning and mentioning

- **Assign** a task to the teammate who should act on it. Assignments show up in their Review inbox and notifications.
- **@mention** anyone in a comment to pull them in without reassigning.
- **Comment** on the task itself or anchor feedback to the exact spot — a frame range or region — so nobody has to guess which moment you mean.

Reviews of synthetic material (voice replacements, generated output) show the source evidence and the generated result side by side, and the preview carries Studio's visible disclosure.

## Sharing outside the workspace

For people without a Studio account, create an **external review link**. Studio generates a one-time review proxy and serves it from a tokenized public page:

- **Watermarked** — video gets a persistent overlay, images get a visible watermark, audio is delivered as a watermarked video proxy. The original is never exposed, and its location is never revealed.
- **Expiring** — you set the expiry when creating the link.
- **View-limited** — optionally cap the number of times the link can be opened.
- **Revocable** — kill the link at any time; it stops working immediately.

A link stops working after expiry, view exhaustion, or revocation — whichever comes first.

## Notifications

The bell in the navigation shows your in-app inbox: assignments, mentions, state changes, and finished jobs.

On the **Notifications** page, under **Delivery preferences**, choose how each of these reaches you:

- **In-app inbox** — always available.
- **Email** — immediate, or a **daily digest** at an hour you pick. If the deployment has no email configured, your preference is kept and takes effect once an admin sets it up.
- **Slack** and **Microsoft Teams** — available when an administrator has connected them; Teams delivery uses Adaptive Cards through a Workflows webhook.

Pick immediate email for things you act on same-day, and the digest for everything else.
