"""Help article endpoints: docs/user markdown with YAML-style frontmatter."""

import httpx

from studio.services import user_docs
from tests.conftest import requires_db

pytestmark = requires_db

_GETTING_STARTED = """\
---
slug: getting-started
title: Getting Started
audience: everyone
routes:
  - /
  - /projects
order: 1
---

# Getting Started

Create a project, upload media, and queue processing.
"""

_SPEAKER_REVIEW = """\
---
slug: speaker-review
title: Reviewing Speakers
audience: reviewer
routes: [/media, /identities]
order: 2
---

Confirm or reject speaker matches from the review queue.
"""


async def test_help_empty_when_docs_dir_missing(api, tmp_path, monkeypatch, settings):
    client, application = api
    monkeypatch.setattr(settings, "user_docs_dir", tmp_path / "absent")

    response = await client.get("/api/v1/help")
    assert response.status_code == 200
    assert response.json() == {"articles": []}
    assert (await client.get("/api/v1/help/getting-started")).status_code == 404

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as anonymous:
        assert (await anonymous.get("/api/v1/help")).status_code == 401


async def test_help_lists_and_serves_articles(api, tmp_path, monkeypatch, settings):
    client, _application = api
    docs = tmp_path / "user-docs"
    docs.mkdir()
    (docs / "speaker-review.md").write_text(_SPEAKER_REVIEW, encoding="utf-8")
    (docs / "getting-started.md").write_text(_GETTING_STARTED, encoding="utf-8")
    monkeypatch.setattr(settings, "user_docs_dir", docs)

    listing = await client.get("/api/v1/help")
    assert listing.status_code == 200
    articles = listing.json()["articles"]
    assert [article["slug"] for article in articles] == ["getting-started", "speaker-review"]
    assert articles[0] == {
        "slug": "getting-started",
        "title": "Getting Started",
        "audience": "everyone",
        "routes": ["/", "/projects"],
        "order": 1,
    }
    assert articles[1]["audience"] == "reviewer"
    assert articles[1]["routes"] == ["/media", "/identities"]

    detail = await client.get("/api/v1/help/getting-started")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["slug"] == "getting-started"
    assert payload["title"] == "Getting Started"
    assert payload["markdown"].startswith("# Getting Started")
    assert "slug:" not in payload["markdown"]

    assert (await client.get("/api/v1/help/never-written")).status_code == 404


async def test_help_slug_validation_blocks_traversal(api, tmp_path, monkeypatch, settings):
    client, _application = api
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "getting-started.md").write_text(_GETTING_STARTED, encoding="utf-8")
    (tmp_path / "secret.md").write_text("---\ntitle: Secret\n---\nhidden", encoding="utf-8")
    monkeypatch.setattr(settings, "user_docs_dir", docs)

    for slug in ("../secret", "..%2Fsecret", "..%5Csecret", "Getting-Started", "secret."):
        response = await client.get(f"/api/v1/help/{slug}")
        assert response.status_code == 404, slug
    assert user_docs.load_article(docs, "../secret") is None
    assert user_docs.load_article(docs, "..\\secret") is None
    assert user_docs.load_article(docs, "getting-started") is not None
