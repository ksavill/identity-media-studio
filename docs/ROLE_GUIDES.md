# Role guides

Studio has two application roles: administrator and member. Both operate inside the
same local workspace.

## Members

Members can browse projects and media, run processing, work with identities, review
evidence, edit timelines, create supported outputs, and use assigned developer-token
scopes.

Editorial review tools support assignments, comments, mentions, annotations, identity
confirmation, correction, merge/split workflows, and quality state. These records
coordinate work but do not delay jobs.

## Administrators

Administrators additionally manage:

- users, sessions, service accounts, and developer tokens;
- system settings and secrets;
- model providers, evaluations, routing, and runtime cache;
- storage verification, lifecycle, backup, and recovery;
- workflow recipes, templates, webhooks, and notification channels;
- operational dashboards, security-event review, audit export, and emergency controls.

## External reviewers

External reviewers receive a tokenized, expiring link to a watermarked proxy. The link
can enforce an expiry and maximum-view count and can be revoked directly.
