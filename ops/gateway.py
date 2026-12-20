import hmac
import os

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
secret = os.environ["SCHOLARBENCH_PREVIEW_SECRET"]
if len(secret) != 64:
    raise RuntimeError("Invalid preview credential")
routes = {
    ("POST", "python", "ask"), ("POST", "python", "evaluate"),
    ("POST", "python", "documents"),
}
routes |= {
    ("GET", "python", f"research/{name}")
    for name in ("library", "history", "usage", "discover", "page", "pdf")
}
routes |= {
    ("POST", "python", f"research/{name}")
    for name in ("upload", "bookmark", "import", "search-library", "account", "logout", "clear-chat", "embeddings")
}


@app.api_route("/{backend}/{path:path}", methods=["GET", "POST"])
async def forward(backend: str, path: str, request: Request):
    supplied = request.headers.get("CF-Access-Client-Secret", "")
    if not hmac.compare_digest(supplied.encode(), secret.encode()):
        return Response(status_code=401)
    if (request.method, backend, path) not in routes:
        return Response(status_code=404)
    port = 8001
    request_headers = {"Content-Type": request.headers["Content-Type"]} if "Content-Type" in request.headers else {}
    session = request.cookies.get("scholar_session", "")
    if len(session) == 64 and all(char in "0123456789abcdef" for char in session):
        request_headers["Cookie"] = f"scholar_session={session}"
    if request.method == "POST":
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 4_500_000:
                return Response(status_code=413)
    else:
        body = b""
    # A shared cookie jar could replay cookies from previous guests.
    client = httpx.AsyncClient(timeout=310, trust_env=False)
    try:
        outgoing = client.build_request(
            request.method, f"http://127.0.0.1:{port}/{path}",
            params=request.query_params, headers=request_headers, content=bytes(body),
        )
        upstream = await client.send(outgoing, stream=True)
    except httpx.HTTPError:
        await client.aclose()
        return Response(status_code=502)
    headers = {
        name: upstream.headers[name] for name in ("content-type", "content-disposition")
        if name in upstream.headers
    }
    if upstream.headers.get("set-cookie", "").startswith("scholar_session="):
        headers["Set-Cookie"] = upstream.headers["set-cookie"] + "; Secure"
    headers["Cache-Control"] = "private, no-store, no-transform"
    headers["X-Accel-Buffering"] = "no"

    async def chunks():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(chunks(), status_code=upstream.status_code, headers=headers)
