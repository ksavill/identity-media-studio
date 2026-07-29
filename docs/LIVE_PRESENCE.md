# Live editor and reviewer presence

Identity Media Studio shows who is currently viewing or editing a project sequence and
who is reviewing a project task. Presence is a short-lived collaboration hint, not an
activity-monitoring or edit-locking system.

## User experience

The nonlinear editor and project-scoped Production review workspace show a **Live**
strip with:

- the current user and active colleagues;
- `viewing`, `editing`, or `reviewing` state;
- whether a person is on the current sequence/task; and
- a collapsed tab count when the same person has duplicate tabs in the same context.

Editor state changes from viewing to editing when the local timeline has unsaved
changes. Review work is shown as reviewing. Presence does not replace optimistic
timeline/review version checks: two people can still work at once, and the existing
conflict response protects against silent overwrites.

## Lease contract

Each visible browser surface creates a random tab client ID and refreshes a 60-second
lease every 20 seconds. A lease is bound to:

- the authenticated human account and revocable login session;
- one browser-surface client ID;
- one project;
- the `editor` or `review` surface;
- an optional edit-sequence or review-thread context that must belong to that project;
  and
- an allowed state (`viewing`/`editing` for the editor,
  `viewing`/`reviewing` for review).

The browser removes its lease when the page unmounts, the tab becomes hidden, or
`pagehide` fires. A visible tab recreates it on return. Network loss, process death,
or an unclean browser exit needs no explicit cleanup: the lease expires after 60
seconds and is physically pruned during subsequent presence activity.

The API caps a login session at 20 simultaneous active tab leases. A PostgreSQL
transaction advisory lock makes that limit deterministic across API processes.

## Privacy and security

Presence deliberately stores only user/session ownership, random tab ID, project,
surface, optional context UUID, bounded state, and lease timestamps.

It does **not** store or transmit:

- cursor coordinates, playhead time, selections, ranges, or viewport;
- typed text, comments, timeline snapshots, media content, or evidence;
- browser/device fingerprint, user agent, IP address, or network hash;
- idle-duration or productivity metrics; or
- a durable activity/audit history.

Only active workspace users can already access project surfaces in the current
workspace access model. Responses expose colleague email, bounded context/state,
tab count, and lease times, but never the login-session or tab client IDs. Personal and
service API tokens cannot publish or read presence.

Ordinary heartbeat refreshes do not broadcast. Creation, context/state changes, and
explicit departure emit a content-free SSE invalidation containing only `kind:
presence` and the project ID. Browsers then refetch authenticated presence. Expiry is
also enforced by a 20-second UI refetch, so a missing departure event cannot make a
person look permanently active.

## API

`PUT /projects/{project_id}/presence/{client_id}` accepts:

```json
{
  "surface": "editor",
  "context_id": "sequence-uuid-or-null",
  "state": "editing"
}
```

It is idempotent for that login session and client ID and returns `204`.

`GET /projects/{project_id}/presence` accepts optional `surface` and `context_id`
filters. It returns active, grouped participants plus the lease duration. Multiple
tabs are grouped only when user, surface, context, and state match.

`DELETE /projects/{project_id}/presence/{client_id}` removes only a lease owned by the
current login session. It is idempotent and returns `204`, so another user cannot remove
a colleague by guessing a client ID.

## Verification and production acceptance

Unit tests cover all valid surface/state combinations, misleading combinations,
short lease bounds, and the tab limit. The PostgreSQL API lifecycle covers two human
sessions on editor/review contexts, ownership validation, content-free responses,
current-user marking, surface filters, cross-session deletion protection, explicit
departure, expiry, and physical pruning.

Before production, run that database scenario and a real multi-browser acceptance
matrix covering two users, multiple tabs, background throttling, sleep/wake, network
loss, session revocation, editor conflict handling, mobile visibility behavior, and
multiple API processes.
