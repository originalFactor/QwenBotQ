# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Typed DeepSeek Search / Fetch API ports and caller-owned HTTP transport."""

import base64
import binascii
from dataclasses import dataclass, field
from typing import Annotated, Literal, Protocol
from urllib.parse import urlsplit

from httpx2 import AsyncClient
from pydantic import AfterValidator, BaseModel, Field, model_validator


def _http_url(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or any(char.isspace() for char in value)
    ):
        raise ValueError("需要不含用户名或密码的 HTTP/HTTPS URL")
    return value


WebURL = Annotated[str, Field(min_length=1, max_length=8192), AfterValidator(_http_url)]
SearchQuery = Annotated[str, Field(min_length=1, max_length=10000, pattern=r"\S")]
SearchCount = Annotated[int, Field(ge=1, le=50)]


class ImageRegion(BaseModel):
    x_min: float = Field(default=0, ge=0, le=1)
    y_min: float = Field(default=0, ge=0, le=1)
    x_max: float = Field(default=1, ge=0, le=1)
    y_max: float = Field(default=1, ge=0, le=1)

    @model_validator(mode="after")
    def valid_region(self) -> "ImageRegion":
        if self.x_max <= self.x_min or self.y_max <= self.y_min:
            raise ValueError("图片区域的最大坐标必须大于最小坐标")
        return self


class SearchImageInput(BaseModel):
    url: WebURL | None = None
    base64: str | None = Field(default=None, repr=False, max_length=44739244)
    region: ImageRegion | None = None

    @model_validator(mode="after")
    def valid_source(self) -> "SearchImageInput":
        if (self.url is None) == (self.base64 is None):
            raise ValueError("image.url 与 image.base64 必须且只能提供一个")
        if self.base64 is not None:
            try:
                decoded = base64.b64decode(self.base64, validate=True)
            except (ValueError, binascii.Error) as error:
                raise ValueError("需要不带 data: 前缀的标准 Base64") from error
            if not decoded or len(decoded) > 32 * 1024 * 1024:
                raise ValueError("查询图片必须非空且不超过32 MiB")
        return self


class TextSearchPage(BaseModel):
    title: str
    url: str
    snippet: str = ""
    summary: str = ""
    content: str = ""
    rerank_score: float | None = None
    site_name: str | None = None
    site_icon: str | None = None
    date: str | None = None
    authority: int | None = None


class ImageSearchContentText(BaseModel):
    type: Literal["text"]
    text: str


class ImageSearchContentImage(BaseModel):
    type: Literal["image"]
    img_url: str
    img_alt: str = ""


class SearchResultImage(BaseModel):
    originurl: str | None = None
    image_alt: str = ""
    url: str | None = None
    thumbnail_url: str | None = None


class ImageSearchPage(BaseModel):
    title: str
    url: str
    image: SearchResultImage
    snippet: str = ""
    summary: str = ""
    content: list[
        Annotated[
            ImageSearchContentText | ImageSearchContentImage,
            Field(discriminator="type"),
        ]
    ] = Field(default_factory=list)
    rerank_score: float | None = None
    site_name: str | None = None
    site_icon: str | None = None
    date: str | None = None
    authority: int | None = None


class TextSearchResult(BaseModel):
    type: Literal["text"]
    results: list[TextSearchPage]


class ImageSearchResult(BaseModel):
    type: Literal["text_to_image", "image_to_image"]
    results: list[ImageSearchPage]


class FetchResult(BaseModel):
    title: str
    content: str


class DeepSeekSearchClient(Protocol):
    async def text_search(
        self,
        query: str,
        *,
        count: int = 10,
        ori_question: str | None = None,
        localization: str = "",
        need_content: bool = False,
    ) -> TextSearchResult: ...

    async def image_search(
        self,
        query: str | None = None,
        *,
        image: SearchImageInput | None = None,
        count: int = 10,
        ori_question: str | None = None,
        localization: str = "",
        need_content: bool = False,
    ) -> ImageSearchResult: ...


class FetchClient(Protocol):
    async def fetch(self, url: str) -> FetchResult: ...


class _SearchRequest(BaseModel):
    type: Literal["text", "text_to_image", "image_to_image"]
    query: SearchQuery | None = None
    image: SearchImageInput | None = None
    count: SearchCount = 10
    ori_question: SearchQuery | None = None
    localization: str = ""
    need_content: bool = False

    @model_validator(mode="after")
    def valid_search(self) -> "_SearchRequest":
        if self.type == "image_to_image":
            if self.image is None:
                raise ValueError("以图搜图需要 image")
        elif self.query is None or self.image is not None:
            raise ValueError("文本搜索与以文搜图需要 query，且不能携带 image")
        return self


class _FetchRequest(BaseModel):
    url: WebURL


@dataclass(frozen=True)
class DeepSeekWebClient:
    http: AsyncClient
    base: str
    token: str = field(repr=False)

    async def _post(self, operation: str, body: BaseModel) -> object:
        response = await self.http.post(
            f"{self.base.rstrip('/')}/tools/{operation}",
            headers={"Authorization": f"Bearer {self.token}"},
            json=body.model_dump(exclude_none=True),
        )
        response.raise_for_status()
        return response.json()

    async def text_search(
        self,
        query: str,
        *,
        count: int = 10,
        ori_question: str | None = None,
        localization: str = "",
        need_content: bool = False,
    ) -> TextSearchResult:
        body = _SearchRequest(
            type="text",
            query=query,
            count=count,
            ori_question=ori_question,
            localization=localization,
            need_content=need_content,
        )
        return TextSearchResult.model_validate(await self._post("search", body))

    async def image_search(
        self,
        query: str | None = None,
        *,
        image: SearchImageInput | None = None,
        count: int = 10,
        ori_question: str | None = None,
        localization: str = "",
        need_content: bool = False,
    ) -> ImageSearchResult:
        body = _SearchRequest(
            type="image_to_image" if image is not None else "text_to_image",
            query=query,
            image=image,
            count=count,
            ori_question=ori_question,
            localization=localization,
            need_content=need_content,
        )
        return ImageSearchResult.model_validate(await self._post("search", body))

    async def fetch(self, url: str) -> FetchResult:
        body = _FetchRequest(url=url)
        return FetchResult.model_validate(await self._post("fetch", body))
