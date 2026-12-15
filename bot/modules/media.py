"""Bounded retrieval of user-supplied links and Discord images."""

import asyncio
import hashlib
import io
import ipaddress
import re
import socket
import zlib
from html.parser import HTMLParser

import aiohttp
from PIL import Image
from yarl import URL

from .error_info import ErrorInfo, report_failure

_LINK = re.compile(r"""https?://[^\s<>"「」『』、。]+""", re.I)
_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
_TEXT = {"text/plain", "text/html"}


class DownloadError(ValueError):
    def __init__(self, status):
        super().__init__("Download failed")
        self.status = status


def _public(address):
    ip = ipaddress.ip_address(address)
    if (
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or (ip.version == 6 and ip.is_site_local)
    ):
        raise ValueError("Non-public address")


class _Pinned(aiohttp.abc.AbstractResolver):
    """Keep the original HTTPS name for Host and TLS, pin only socket addresses."""

    def __init__(self, host, records):
        self.host = host
        self.records = records

    async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
        if host != self.host or port != 443:
            raise ValueError("Unexpected destination")
        return self.records

    async def close(self):
        pass


async def _destination(url):
    host = url.raw_host
    if (
        url.scheme != "https"
        or not host
        or "%" in host
        or url.port != 443
        or url.raw_user is not None
        or url.raw_password is not None
    ):
        raise ValueError("Invalid HTTPS link")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        # aiohttp skips its resolver for IP literals.
        _public(host)
    addresses = await asyncio.get_running_loop().getaddrinfo(
        host, 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
    )
    records = []
    for family, _, proto, _, address in addresses:
        _public(address[0])
        records.append(
            dict(
                hostname=host,
                host=address[0],
                port=443,
                family=family,
                proto=proto,
                flags=socket.AI_NUMERICHOST,
            )
        )
    if not records:
        raise ValueError("No address")
    return _Pinned(host, records)


async def _read(response, limit):
    encoding = response.headers.get("Content-Encoding", "identity").lower()
    if encoding not in {"identity", "gzip"}:
        raise ValueError("Unsupported encoding")
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS) if encoding == "gzip" else None
    data = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        if decoder:
            chunk = decoder.decompress(chunk, limit + 1 - len(data))
        if len(data) + len(chunk) > limit:
            raise ValueError("Response too large")
        data.extend(chunk)
    if decoder and (not decoder.eof or decoder.unused_data):
        raise ValueError("Invalid gzip")
    return bytes(data)


async def _fetch(source, max_image_bytes, image_only):
    url = URL(source)
    async with asyncio.timeout(10):
        for hop in range(4):
            resolver = await _destination(url)
            async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(resolver=resolver),
                cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False,
                headers={"Accept-Encoding": "gzip, identity"},
            ) as session:
                async with session.get(url, allow_redirects=False) as response:
                    if response.status in {301, 302, 303, 307, 308} and hop < 3:
                        url = url.join(URL(response.headers["Location"]))
                        continue
                    if response.status != 200:
                        raise DownloadError(response.status)
                    mime = response.content_type
                    if mime in _FORMATS:
                        return await _read(response, max_image_bytes), mime
                    if image_only or mime not in _TEXT:
                        raise ValueError("Unsupported content")
                    data = await _read(response, 2 * 1024 * 1024)
                    return data.decode(response.charset or "utf-8"), mime


class _Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden = tag

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None

    def handle_data(self, data):
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def _extract(data, mime):
    if "\0" in data:
        raise ValueError("Binary data")
    if mime == "text/html":
        parser = _Body()
        parser.feed(data)
        parser.close()
        data = " ".join(parser.parts)
    if not data.strip():
        raise ValueError("Empty body")
    return data.strip()[:12000]


def _validate(data, mime):
    with Image.open(io.BytesIO(data), formats=[_FORMATS[mime]]) as image:
        if image.width * image.height > 25_000_000:
            raise ValueError("Too many pixels")
        image.load()


def _links(text):
    for match in _LINK.finditer(text):
        link = match.group().rstrip(".,!）")
        for left, right in (("(", ")"), ("[", "]")):
            extra = link.count(right) - link.count(left)
            if extra > 0 and link.endswith(right * extra):
                link = link[:-extra]
        yield link


async def prepare(text, attachments, reply_images, options, vision, guild=None):
    """Return untrusted context, current attachment records, and user-facing warnings."""
    tools = options["tools"]
    context, images, warnings = [], [], []
    links = list(_links(text))
    if links and not tools["url_reader"]:
        warnings.append("URL読み取りが無効です。本文を貼り付けてください。")
        links = []
    if len(links) > 3:
        warnings.append("URLは先頭3件まで読み取ります。")

    seen = {}
    for label, sources in (
        ("添付", attachments),
        ("URL", links[:3]),
        ("返信元", reply_images),
    ):
        for index, source in enumerate(sources, 1):
            is_link = label == "URL"
            name = source if is_link else f"{label}画像{index}"
            if not is_link and len(seen) >= tools["max_images"]:
                warnings.append(f"{name} は画像数の上限を超えたため除外しました。")
                continue
            try:
                data, mime = await _fetch(source, tools["max_image_bytes"], not is_link)
                if mime in _TEXT:
                    context.append(f"{source}\n{_extract(data, mime)}")
                    continue
                digest = hashlib.sha256(data).digest()
                if digest in seen:
                    previous = seen[digest]
                    if previous is not None and is_link:
                        context[previous] += f"\n同一画像 {source}"
                    elif previous is None:
                        warnings.append(f"{name} は読み取れなかった画像と同一です。")
                    continue
                if len(seen) >= tools["max_images"]:
                    warnings.append(f"{name} は画像数の上限を超えたため除外しました。")
                    continue
                await asyncio.to_thread(_validate, data, mime)
                seen[digest] = None
                if label == "添付":
                    images.append((data, mime, None))
                description = await vision(data, mime)
                if not isinstance(description, str) or not description.strip():
                    raise ValueError("No description")
                seen[digest] = len(context)
                context.append(f"{name}\n{description}")
                if label == "添付":
                    images[-1] = (data, mime, description)
            except Exception as exc:
                # Do not include signed URLs or provider payloads in diagnostics.
                action = f"{index}件目のURL" if is_link else name
                fallback = (
                    ErrorInfo("URL_READ_FAILED", "URLを読み取れません。本文を貼り付けてください。")
                    if is_link else ErrorInfo("IMAGE_READ_FAILED", "画像を読み取れません。")
                )
                warnings.append(report_failure(guild, action, exc, fallback))
    if warnings and not context and not text.strip():
        warnings.append("画像を再添付してください。")
    return context, images, warnings
