"""User-facing help articles: docs/user markdown with simple YAML-style frontmatter.

Articles are tiny and re-read per request; the directory may be absent entirely
(container images without docs), in which case every loader degrades to "no
articles" instead of failing.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

from studio.core.config import Settings

SLUG_PATTERN = re.compile(r"^[a-z0-9-]+$")

_ORDER_LAST = 1_000_000


@dataclass(frozen=True)
class HelpArticle:
    slug: str
    title: str
    audience: str
    routes: list[str] = field(default_factory=list)
    order: int = _ORDER_LAST
    markdown: str = ""


def _source_repo_root() -> Path | None:
    try:
        return Path(__file__).resolve().parents[4]
    except (IndexError, OSError):
        return None


def resolve_docs_dir(settings: Settings) -> Path | None:
    """Configured docs directory, else <repo>/docs/user when running from source."""
    if settings.user_docs_dir is not None:
        return settings.user_docs_dir
    root = _source_repo_root()
    if root is None:
        return None
    try:
        default = root / "docs" / "user"
        return default if default.is_dir() else None
    except OSError:
        return None


def capabilities_registry_path() -> Path | None:
    """<repo>/docs/capabilities.json when present; None in stripped deployments."""
    root = _source_repo_root()
    if root is None:
        return None
    try:
        path = root / "docs" / "capabilities.json"
        return path if path.is_file() else None
    except OSError:
        return None


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def _split_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Parse the frontmatter subset the docs use: `key: value`, `[a, b]`, `- item`."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: dict[str, object] = {}
    current_list: list[str] | None = None
    body_start: int | None = None
    for index, line in enumerate(lines[1:], start=1):
        stripped = line.strip()
        if stripped == "---":
            body_start = index + 1
            break
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list is not None:
            current_list.append(_unquote(stripped[2:].strip()))
            continue
        if ":" not in stripped:
            continue
        key, _, raw_value = stripped.partition(":")
        key = key.strip()
        value = raw_value.strip()
        current_list = None
        if not value:
            current_list = []
            meta[key] = current_list
        elif value.startswith("[") and value.endswith("]"):
            meta[key] = [
                _unquote(item.strip()) for item in value[1:-1].split(",") if item.strip()
            ]
        else:
            meta[key] = _unquote(value)
    if body_start is None:
        # No closing delimiter: treat the whole document as body.
        return {}, text
    return meta, "\n".join(lines[body_start:]).lstrip("\n")


def _read_article(path: Path) -> HelpArticle | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    meta, body = _split_frontmatter(text)
    slug = str(meta.get("slug") or path.stem).strip()
    if SLUG_PATTERN.fullmatch(slug) is None:
        return None
    routes_value = meta.get("routes")
    try:
        order = int(str(meta.get("order")))
    except (TypeError, ValueError):
        order = _ORDER_LAST
    return HelpArticle(
        slug=slug,
        title=str(meta.get("title") or slug.replace("-", " ").title()),
        audience=str(meta.get("audience") or "everyone"),
        routes=(
            [str(route) for route in routes_value] if isinstance(routes_value, list) else []
        ),
        order=order,
        markdown=body,
    )


def load_articles(directory: Path | None) -> list[HelpArticle]:
    """Every parseable article in the directory, sorted by (order, slug)."""
    if directory is None:
        return []
    try:
        candidates = sorted(directory.glob("*.md"))
    except OSError:
        return []
    articles = [
        article for article in (_read_article(path) for path in candidates) if article is not None
    ]
    articles.sort(key=lambda article: (article.order, article.slug))
    return articles


def load_article(directory: Path | None, slug: str) -> HelpArticle | None:
    """One article by validated slug; slugs never resolve outside the directory."""
    if directory is None or SLUG_PATTERN.fullmatch(slug) is None:
        return None
    path = directory / f"{slug}.md"
    try:
        exists = path.is_file()
    except OSError:
        exists = False
    if exists:
        article = _read_article(path)
        if article is not None and article.slug == slug:
            return article
    # A frontmatter slug may differ from the filename; fall back to a scan.
    for article in load_articles(directory):
        if article.slug == slug:
            return article
    return None
