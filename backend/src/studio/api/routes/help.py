"""In-app help: user documentation articles served from docs/user markdown."""

from fastapi import APIRouter, Depends, HTTPException

from studio.api.deps import get_app_settings, require_user
from studio.core.config import Settings
from studio.services import user_docs

router = APIRouter(tags=["help"], dependencies=[Depends(require_user)])


def _summary(article: user_docs.HelpArticle) -> dict:
    return {
        "slug": article.slug,
        "title": article.title,
        "audience": article.audience,
        "routes": article.routes,
        "order": article.order,
    }


@router.get("/help")
async def list_help_articles(settings: Settings = Depends(get_app_settings)):
    directory = user_docs.resolve_docs_dir(settings)
    return {"articles": [_summary(article) for article in user_docs.load_articles(directory)]}


@router.get("/help/{slug}")
async def get_help_article(slug: str, settings: Settings = Depends(get_app_settings)):
    article = user_docs.load_article(user_docs.resolve_docs_dir(settings), slug)
    if article is None:
        raise HTTPException(404, "help article not found")
    return {**_summary(article), "markdown": article.markdown}
