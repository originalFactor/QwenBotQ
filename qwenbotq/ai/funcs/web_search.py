# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Bocha transport; credentials and HTTP lifecycle belong to the caller."""

from dataclasses import dataclass, field

from httpx2 import AsyncClient

from ..tools import SearchImage, SearchPage, WebSearchResult


@dataclass(frozen=True)
class BochaSearchClient:
    http: AsyncClient
    endpoint: str
    token: str = field(repr=False)

    async def search(
        self, query: str, *, freshness: str, include: str, exclude: str, count: int
    ) -> WebSearchResult:
        response = await self.http.post(
            self.endpoint,
            headers={"Authorization": f"Bearer {self.token}"},
            json={
                "query": query,
                "freshness": freshness,
                "summary": True,
                "include": include,
                "exclude": exclude,
                "count": count,
            },
        )
        response.raise_for_status()
        data = response.json()["data"]
        return WebSearchResult(
            pages=[
                SearchPage(
                    title=page["name"],
                    url=page["url"],
                    summary=page.get("summary") or "",
                    publishedAt=page.get("datePublished") or "",
                )
                for page in (data.get("webPages") or {}).get("value", [])
            ],
            images=[
                SearchImage.model_validate(image)
                for image in (data.get("images") or {}).get("value", [])
            ],
        )
