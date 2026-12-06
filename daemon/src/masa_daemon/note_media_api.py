"""Paket C: Not medyası HTTP uçları — POST /api/notes/media (akış yükleme), GET/HEAD /media/notes/{sha256} (Range 206).

Güvenlik:
- Yükleme: X-Masa-Token / Authorization: Bearer başlığıyla kimlik doğrulama; Host/Origin `app.py` host_guard'da.
- Sunum: Kısa ömürlü medyaya özgü HMAC imzalı URL (?exp=...&sig=...); ana token URL'de taşınmaz.
- Yanıtta doğrulanmış Content-Type, X-Content-Type-Options: nosniff, sandbox CSP ve dar CORS (ALLOWED_ORIGINS).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import BinaryIO
from urllib.parse import unquote

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import auth
from .hook_api import _extract_token
from .note_media import STREAM_CHUNK, MediaError, NoteMediaStore, parse_range

_CORS_METHODS = "GET, HEAD, POST, OPTIONS"
_CORS_HEADERS = "X-Masa-Token, Authorization, Content-Type, X-Masa-Filename, Range"
_CORS_EXPOSE = "Content-Range, Accept-Ranges, Content-Length"


def _cors_headers(headers: Mapping[str, str]) -> dict[str, str]:
    origin = headers.get("origin")
    if origin and origin in auth.ALLOWED_ORIGINS:
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": _CORS_METHODS,
            "Access-Control-Allow-Headers": _CORS_HEADERS,
            "Access-Control-Expose-Headers": _CORS_EXPOSE,
            "Vary": "Origin",
        }
    return {}


async def _iter_file(fh: BinaryIO, start: int, length: int) -> AsyncIterator[bytes]:
    """Yanıt başlamadan açılmış tutamaktan akıtır; tutamak her durumda burada kapanır."""
    remaining = length
    try:
        if start:
            await asyncio.to_thread(fh.seek, start)
        while remaining > 0:
            chunk = await asyncio.to_thread(fh.read, min(STREAM_CHUNK, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk
    finally:
        await asyncio.to_thread(fh.close)


def setup(app: FastAPI, store: NoteMediaStore, token: str) -> None:
    app.state.note_media = store

    async def _startup() -> None:
        await asyncio.to_thread(store.gc_startup)

    app.router.add_event_handler("startup", _startup)

    @app.options("/api/notes/media")
    async def options_upload(request: Request) -> Response:
        return Response(status_code=204, headers=_cors_headers(request.headers))

    @app.options("/media/notes/{sha256:path}")
    async def options_media(request: Request, sha256: str) -> Response:  # noqa: ARG001
        return Response(status_code=204, headers=_cors_headers(request.headers))

    @app.post("/api/notes/media")
    async def upload_media(request: Request) -> JSONResponse:
        cors = _cors_headers(request.headers)
        given = _extract_token(request.headers)
        if not given or not auth.token_ok(given, token):
            return JSONResponse({"detail": "token geçersiz"}, status_code=401, headers=cors)

        raw_name = request.headers.get("x-masa-filename")
        filename = unquote(raw_name) if raw_name else None
        content_len: int | None = None
        if cl := request.headers.get("content-length"):
            try:
                content_len = int(cl)
                if content_len < 0:
                    content_len = None
            except ValueError:
                content_len = None

        try:
            saved = await store.save_stream(
                request.stream(),
                original_name=filename,
                content_length=content_len,
            )
        except MediaError as e:
            return JSONResponse({"detail": e.message, "code": e.code}, status_code=e.status_code, headers=cors)

        return JSONResponse(
            {
                "sha256": saved.sha256,
                "mime": saved.mime,
                "kind": saved.kind,
                "size_bytes": saved.size_bytes,
                "original_name": saved.original_name,
                "created_at": saved.created_at,
                "url": saved.url,
                "url_expires_at": saved.url_expires_at,
            },
            status_code=201,
            headers={**cors, "X-Content-Type-Options": "nosniff"},
        )

    async def _serve_media(request: Request, sha256: str, *, head_only: bool) -> Response:
        cors = _cors_headers(request.headers)
        exp = request.query_params.get("exp")
        sig = request.query_params.get("sig")
        if not store.signer.verify(sha256, exp, sig):
            return JSONResponse(
                {"detail": "medya imzası geçersiz veya süresi dolmuş"},
                status_code=403,
                headers={**cors, "X-Content-Type-Options": "nosniff"},
            )
        if head_only:
            found = await asyncio.to_thread(store.lookup_blob, sha256)
            opened = None if found is None else (None, found[1], found[2])
        else:
            opened = await asyncio.to_thread(store.open_blob, sha256)
        if opened is None:
            return JSONResponse(
                {"detail": "medya bulunamadı"},
                status_code=404,
                headers={**cors, "X-Content-Type-Options": "nosniff"},
            )
        fh, mime, total_size = opened
        base_headers = {
            **cors,
            "Content-Type": mime,
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Accept-Ranges": "bytes",
            "Cache-Control": f"private, max-age={store.signer.ttl_s}",
            "ETag": f'"{sha256}"',
        }
        range_header = request.headers.get("range")
        if range_header:
            parsed = parse_range(range_header, total_size)
            if parsed is None:
                if fh is not None:
                    fh.close()
                return Response(
                    status_code=416,
                    headers={**base_headers, "Content-Range": f"bytes */{total_size}"},
                )
            start, end = parsed
            length = end - start + 1
            headers = {
                **base_headers,
                "Content-Range": f"bytes {start}-{end}/{total_size}",
                "Content-Length": str(length),
            }
            if fh is None:
                return Response(status_code=206, headers=headers)
            return StreamingResponse(_iter_file(fh, start, length), status_code=206, headers=headers, media_type=mime)

        headers = {**base_headers, "Content-Length": str(total_size)}
        if fh is None:
            return Response(status_code=200, headers=headers)
        return StreamingResponse(_iter_file(fh, 0, total_size), status_code=200, headers=headers, media_type=mime)

    @app.get("/media/notes/{sha256:path}")
    async def get_media(request: Request, sha256: str) -> Response:
        return await _serve_media(request, sha256, head_only=False)

    @app.head("/media/notes/{sha256:path}")
    async def head_media(request: Request, sha256: str) -> Response:
        return await _serve_media(request, sha256, head_only=True)
