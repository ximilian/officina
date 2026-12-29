"""A small JSON-over-HTTP client shared by the adapters."""

from __future__ import annotations

import re
from collections.abc import Callable, Hashable, Iterator, Mapping, Sequence
from typing import Any

import httpx

from magister.adapters.base import AdapterError

MAX_REASON = 300
_SPACE = re.compile(r"\s+")


class JsonClient:
    def __init__(
        self,
        base_url: str,
        headers: Mapping[str, str],
        *,
        secrets: Sequence[str] = (),
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._secrets = tuple(s for s in secrets if s)
        # No proxies from the environment: the token may travel over plain
        # HTTP, and redirects would forward it to another host.
        self._client = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=dict(headers),
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """The decoded JSON body, or `None` for an empty one."""
        where = f"{method} {path}"
        try:
            response = self._client.request(method, path.lstrip("/"), **kwargs)
        except httpx.HTTPError as error:
            raise AdapterError(
                f"{where} failed: {type(error).__name__}"
            ) from None
        if response.status_code in (401, 403):
            raise AdapterError(f"{where}: invalid token or missing permission")
        if not response.is_success:
            reason = self._reason(response)
            raise AdapterError(
                f"{where} returned {response.status_code}{reason}"
            )
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise AdapterError(f"{where}: the response is not JSON") from None

    def pages(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        page_param: str = "page",
        size_param: str = "limit",
        page_size: int = 50,
        max_pages: int = 100,
        ident: Callable[[Any], Hashable] | None = None,
    ) -> Iterator[Any]:
        """Items of a paged list.

        The server may cap pages below `page_size`, so a short page does not
        end the list: an empty page does, and so does a page with no item not
        seen before when `ident` is given (for endpoints that ignore paging).
        """
        seen: set[Hashable] = set()
        for page in range(1, max_pages + 1):
            query = {**(params or {}), page_param: page, size_param: page_size}
            payload = self.request("GET", path, params=query)
            if payload is None:
                return
            if not isinstance(payload, list):
                raise AdapterError(f"GET {path}: unexpected response")
            items = payload
            if ident is not None:
                keys = [ident(item) for item in payload]
                items = [
                    i
                    for i, k in zip(payload, keys, strict=True)
                    if k not in seen
                ]
                seen.update(keys)
            if not items:
                return
            yield from items
        raise AdapterError(f"GET {path}: more than {max_pages} pages")

    def _reason(self, response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return ""
        text = ""
        if isinstance(body, dict):
            errors = body.get("errorMessages")
            if isinstance(errors, list) and errors:
                text = str(errors[0])
            else:
                text = str(body.get("message") or body.get("error") or "")
        text = _SPACE.sub(" ", text).strip()
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return f": {text[:MAX_REASON]}" if text else ""
