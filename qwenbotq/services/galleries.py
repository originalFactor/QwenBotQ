# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Gallery search with shared pagination, independent of command matchers."""

from dataclasses import dataclass

from ehentaix import EHentaiClient
from httpx import AsyncClient

from ..database.searchstate import (
    clear_search_state,
    get_search_state,
    set_search_state,
)
from .contracts import FeatureError, GalleryInfo, GalleryPage


@dataclass
class GallerySearch:
    page: GalleryPage
    thumbnails: list[bytes | None]


@dataclass(frozen=True)
class GalleryService:
    session_id: str
    cookies: dict[str, str]

    async def search(self, query: str, limit: int, exhentai: bool) -> GalleryPage:
        return (await self.search_page(query, limit, exhentai)).page

    async def next_page(self) -> GalleryPage:
        state = await get_search_state(self.session_id)
        if state is None or not state.query:
            raise FeatureError("没有搜索记录，请先搜索图库。")
        if state.next <= 0:
            raise FeatureError("当前搜索已没有下一页。")
        return (
            await self.search_page(state.query, state.limit, state.exh, state.next)
        ).page

    async def search_page(
        self,
        query: str,
        limit: int,
        exhentai: bool,
        next_id: int | None = None,
        *,
        thumbnails: bool = False,
    ) -> GallerySearch:
        if not query.strip():
            raise FeatureError("搜索词不能为空。")
        if exhentai and not self.cookies:
            raise FeatureError("尚未配置 ExHentai Cookies。")
        async with AsyncClient(cookies=self.cookies) as client:
            result = await EHentaiClient(client=client).search(
                query=query, exhentai=exhentai, next=next_id
            )
            galleries = result.galleries[:limit]
            thumbs = [
                await gallery.thumbnail() if thumbnails else None
                for gallery in galleries
            ]
            page = GalleryPage(
                query=query,
                next_cursor=result.last or None,
                galleries=[
                    GalleryInfo(
                        title=g.title,
                        url=g.url,
                        category=g.type,
                        rating=g.rate,
                        published=g.published.strftime("%Y-%m-%d"),
                        page_count=g.filecount,
                        tags=list(g.tags),
                    )
                    for g in galleries
                ],
            )
        if galleries:
            await set_search_state(
                self.session_id,
                query=query,
                limit=limit,
                exh=exhentai,
                next=result.last,
            )
        else:
            await clear_search_state(self.session_id)
        return GallerySearch(page, thumbs)
