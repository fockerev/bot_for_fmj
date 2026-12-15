import asyncio
import gzip
import io
import socket
from contextlib import asynccontextmanager

import aiohttp
import pytest
from PIL import Image

from bot.modules.media import prepare

BASE = "https://example.org"
LIMIT = 20 * 1024 * 1024
OPTIONS = {"tools": {"url_reader": True, "max_images": 4, "max_image_bytes": LIMIT}}


class Response:
    def __init__(self, data=b"", mime="text/plain", status=200, **headers):
        self.data, self.content_type, self.status = data, mime, status
        self.headers, self.charset, self.content = headers, None, self

    async def iter_chunked(self, size):
        for start in range(0, len(self.data), size):
            yield self.data[start : start + size]


@pytest.fixture
async def pages(monkeypatch):
    routes = {}

    async def resolve(host, port, **kwargs):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", port))]
        if host == "mixed.example":
            records.append(
                (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0))
            )
        return records

    @asynccontextmanager
    async def request(session, url, **kwargs):
        if str(url) not in routes:
            pytest.fail(f"Unexpected GET {url}")
        yield routes[str(url)]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    monkeypatch.setattr(aiohttp.ClientSession, "get", request)
    return routes


async def no_vision(*args):
    pytest.fail("Unexpected vision request")


async def test_T14_extract_limit_and_source(pages):
    pages[BASE] = Response(
        b"<style>x</style><script>x</script><p>" + b"a" * 12001 + b"</p>", "text/html"
    )
    context, images, warnings = await prepare(BASE, [], [], OPTIONS, no_vision)
    assert not warnings and not images
    assert (
        BASE in context[0]
        and "a" * 12000 in context[0]
        and "a" * 12001 not in context[0]
    )
    assert "x" not in context[0].replace(BASE, "")


@pytest.mark.parametrize(
    "location",
    [
        "https://127.0.0.1",
        "https://mixed.example",
        "http://example.org",
        "https://me@example.org",
        "https://example.org:80",
        "https://[::1]",
    ],
)
async def test_T14_unsafe_redirect_never_contacted(pages, location):
    pages[BASE] = Response(status=302, Location=location)
    context, images, warnings = await prepare(BASE, [], [], OPTIONS, no_vision)
    assert not context and not images and warnings


async def test_T14_reject_inflated_text_and_invalid_images(pages):
    pages[BASE] = Response(
        gzip.compress(b"a" * 2097153), **{"Content-Encoding": "gzip"}
    )
    pages[BASE + "/fake"] = Response(b"not png", "image/png")
    pages[BASE + "/wrong"] = Response(png("red"), "image/jpeg")
    context, images, warnings = await prepare(
        f"{BASE} {BASE}/fake {BASE}/wrong {BASE}/extra", [], [], OPTIONS, no_vision
    )
    assert not context and not images and len(warnings) == 4


def png(color):
    buffer = io.BytesIO()
    Image.new("RGB", (1, 1), color).save(buffer, "PNG")
    return buffer.getvalue()


async def test_T15_dedup_order_and_current_attachment_only(pages):
    data = png("red").ljust(LIMIT, b"\0")
    pages[BASE] = pages[BASE + "/same"] = Response(data, "image/png")
    pages[BASE + "/large"] = Response(data + b"x", "image/png")
    pages[BASE + "/url"] = Response(png("green"), "image/png")
    pages[BASE + "/reply"] = Response(png("blue"), "image/png")
    calls = []

    async def vision(raw, mime):
        calls.append((raw, mime))
        return f"image {len(calls)}"

    context, images, warnings = await prepare(
        f"{BASE}/same {BASE}/url",
        [BASE, BASE + "/large"],
        [BASE + "/reply"],
        OPTIONS,
        vision,
    )
    assert calls == [
        (data, "image/png"),
        (png("green"), "image/png"),
        (png("blue"), "image/png"),
    ]
    assert images == [(data, "image/png", "image 1")]
    assert BASE + "/url" in "\n".join(context)
    assert BASE + "/same" in "\n".join(context)
    assert len(warnings) == 1


async def test_T15_expired_attachment(pages):
    pages[BASE] = Response(status=403)
    context, images, warnings = await prepare("", [BASE], [], OPTIONS, no_vision)
    assert not context and not images and "再添付" in "".join(warnings)


@pytest.mark.parametrize(
    "source", ["https://[2606:4700:4700::1111]", BASE + "/wiki/Paris_(mythology)"]
)
async def test_T14_preserves_balanced_source(pages, source):
    pages[source] = Response(b"article")
    context, _, warnings = await prepare(f"<{source}>", [], [], OPTIONS, no_vision)
    assert not warnings
    assert source in context[0]


async def test_T14_address_pinned_after_dns_change(pages, monkeypatch):
    from yarl import URL

    from bot.modules.media import _destination

    resolver = await _destination(URL(BASE))

    async def rebind(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", rebind)
    records = await resolver.resolve("example.org", 443)
    assert [record["host"] for record in records] == ["8.8.8.8"]


async def test_T15_limit_skips_reply_download(pages):
    pages[BASE] = Response(png("red"), "image/png")
    options = {"tools": {**OPTIONS["tools"], "max_images": 1}}

    async def vision(raw, mime):
        return "red"

    context, images, warnings = await prepare(
        "", [BASE], [BASE + "/reply"], options, vision
    )
    assert images and context and warnings


async def test_vision_retry_keeps_validated_bytes(pages):
    raw = png("red")
    pages[BASE] = Response(raw, "image/png")

    async def failed(*args):
        raise TimeoutError()

    _, images, warnings = await prepare("test", [BASE], [], OPTIONS, failed)
    assert images == [(raw, "image/png", None)] and warnings


async def test_download_status_without_url(pages):
    pages[BASE] = Response(status=404)
    _, _, warnings = await prepare(BASE, [], [], OPTIONS, no_vision)
    assert "HTTP 404" in warnings[0] and BASE not in warnings[0]
