from __future__ import annotations

import httpx
import pytest

from magister.adapters.base import AdapterError
from magister.adapters.http import MAX_REASON, JsonClient


def client(handler, **kwargs) -> JsonClient:  # type: ignore[no-untyped-def]
    return JsonClient(
        "https://api.example/base",
        {"X-Test": "1"},
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def test_request_joins_base_path_and_sends_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    assert client(handler).request("GET", "/x/y", params={"a": "1"}) == {
        "ok": True
    }
    assert str(seen[0].url) == "https://api.example/base/x/y?a=1"
    assert seen[0].headers["X-Test"] == "1"


def test_empty_and_204_bodies_are_none() -> None:
    assert client(lambda r: httpx.Response(204)).request("POST", "/x") is None
    assert client(lambda r: httpx.Response(200)).request("POST", "/x") is None


@pytest.mark.parametrize("status", [401, 403])
def test_auth_failures(status: int) -> None:
    http = client(
        lambda r: httpx.Response(status, json={"message": "secret body"})
    )
    with pytest.raises(AdapterError) as failure:
        http.request("GET", "/x")
    assert str(failure.value) == "GET /x: invalid token or missing permission"


def test_status_error_uses_a_short_reason() -> None:
    http = client(lambda r: httpx.Response(422, json={"message": "m" * 1000}))
    with pytest.raises(AdapterError) as failure:
        http.request("POST", "/x")
    assert str(failure.value) == f"POST /x returned 422: {'m' * MAX_REASON}"


def test_reason_formats_and_missing_reason() -> None:
    cases = [
        ({"errorMessages": ["bad key"]}, ": bad key"),
        ({"error": "oops\nline"}, ": oops line"),
        ({"other": 1}, ""),
        ([1], ""),
    ]
    for body, suffix in cases:
        http = client(lambda r, body=body: httpx.Response(400, json=body))
        with pytest.raises(AdapterError) as failure:
            http.request("GET", "/x")
        assert str(failure.value) == f"GET /x returned 400{suffix}"
    http = client(lambda r: httpx.Response(502, text="<html>gateway</html>"))
    with pytest.raises(AdapterError) as failure:
        http.request("GET", "/x")
    assert str(failure.value) == "GET /x returned 502"


def test_network_error_names_only_the_exception_type() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("token=abc")

    with pytest.raises(AdapterError) as failure:
        client(handler).request("GET", "/x")
    assert str(failure.value) == "GET /x failed: ConnectTimeout"


def test_non_json_body() -> None:
    with pytest.raises(AdapterError, match="not JSON"):
        client(lambda r: httpx.Response(200, text="<html>")).request(
            "GET", "/x"
        )


def test_secrets_are_scrubbed_from_reasons() -> None:
    http = client(
        lambda r: httpx.Response(400, json={"message": "bad hunter2 here"}),
        secrets=("hunter2",),
    )
    with pytest.raises(AdapterError) as failure:
        http.request("GET", "/x")
    assert "hunter2" not in str(failure.value)


def test_redirects_are_not_followed() -> None:
    http = client(
        lambda r: httpx.Response(
            302, headers={"Location": "https://evil.example/"}
        )
    )
    with pytest.raises(AdapterError, match="returned 302"):
        http.request("GET", "/x")


def test_pages_stop_on_an_empty_page() -> None:
    data = [[1, 2], [3], []]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json=data[int(request.url.params["page"]) - 1]
        )

    assert list(client(handler).pages("/x")) == [1, 2, 3]


def test_pages_stop_without_new_items_and_accept_null() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"id": 1}, {"id": 2}])

    http = client(handler)
    assert len(list(http.pages("/x", ident=lambda i: i["id"]))) == 2
    assert (
        list(client(lambda r: httpx.Response(200, json=None)).pages("/x")) == []
    )
    assert list(client(lambda r: httpx.Response(200)).pages("/x")) == []


def test_pages_params_and_cap() -> None:
    queries: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(dict(request.url.params))
        return httpx.Response(200, json=[len(queries)])

    http = client(handler)
    with pytest.raises(AdapterError, match="more than 3 pages"):
        list(
            http.pages(
                "/x",
                params={"state": "open"},
                page_param="p",
                size_param="n",
                page_size=7,
                max_pages=3,
            )
        )
    assert queries[0] == {"state": "open", "p": "1", "n": "7"}
    assert len(queries) == 3


def test_pages_reject_non_lists() -> None:
    with pytest.raises(AdapterError, match="unexpected response"):
        list(client(lambda r: httpx.Response(200, json={"a": 1})).pages("/x"))
