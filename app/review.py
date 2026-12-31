"""Loopback classroom mode. Only public diagnostics and empty validation requests cross origins."""
from pathlib import Path
from collections import deque
from datetime import UTC, datetime
import os
import json
import secrets
import hashlib

from fastapi import FastAPI
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, PlainTextResponse
from starlette.staticfiles import StaticFiles

from app.core.config import get_settings


class ReviewAccess:
    def __init__(self, app):
        self.app = app
        self.records = deque(maxlen=100)
        self.source_key = secrets.token_bytes(16)
        self.counter = 0
        self.started = datetime.now(UTC).isoformat()
        self.local = {"http://127.0.0.1:8000", "http://localhost:8000", *get_settings().cors_origins}
        self.public = CORSMiddleware(
            self.check_body, allow_origins=["*"], allow_methods=["GET", "POST", "HEAD"],
            allow_headers=["Content-Type", "X-Request-ID", "Cache-Control", "Pragma"],
            expose_headers=["X-Request-ID"], allow_private_network=True,
        )

    async def check_body(self, scope, receive, send):
        if scope["method"] == "POST":
            request = Request(scope, receive)
            # Never grant cross-site write access. Even {} must pass the real Pydantic route.
            if request.headers.get("content-length", "") not in {"2", "3", "4"}:
                return await PlainTextResponse("Local use only", 403)(scope, receive, send)
            body = await request.body()
            if body.strip() != b"{}":
                return await PlainTextResponse("Local use only", 403)(scope, receive, send)
            scope["review.empty_body"] = True
            first = True

            async def replay():
                nonlocal first
                if first:
                    first = False
                    return {"type": "http.request", "body": body, "more_body": False}
                return await receive()

            return await self.app(scope, replay, send)
        await self.app(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        origin = request.headers.get("origin")
        if scope["path"] == "/review/status" and not origin and request.headers.get("sec-fetch-site", "same-origin") == "same-origin":
            from starlette.responses import JSONResponse
            return await JSONResponse({"started": self.started, "pid": os.getpid(), "records": list(self.records)},
                                      headers={"Cache-Control": "no-store"})(scope, receive, send)
        if scope["path"] in {"/openapi.json", "/api/v1/health", "/api/v1/patrol/plan", "/api/v1/sectors/ingest", "/api/v1/settings/routes"}:
            destination = send
            kind = "脚本自检" if origin == "https://classroom.example" else (
                "本机" if not origin or origin in self.local else
                "本地跨端口" if origin.startswith(("http://127.0.0.1:", "http://localhost:")) else "外部页面")
            record = {"source": kind, "method": request.method, "path": scope["path"]}
            # Correlate requests only for this process. Do not retain hostnames or arbitrary request headers.
            if kind == "外部页面":
                record["group"] = hashlib.blake2s(origin.encode(), key=self.source_key, digest_size=8).hexdigest()
            body = bytearray()
            async def logged(message):
                if message["type"] == "http.response.start":
                    record["status"] = message["status"]
                    if request.method == "GET":
                        record["request_body"] = None
                elif message["type"] == "http.response.body":
                    # Read only the public catalog or empty-object validation response, never mission data.
                    capture = scope["path"] == "/api/v1/patrol/plan" and (
                        (request.method == "GET" and record["status"] == 200) or
                        (request.method == "POST" and record["status"] == 422 and kind != "本机"))
                    if capture and len(body) < 16384:
                        body.extend(message.get("body", b"")[:16384-len(body)])
                    if not message.get("more_body", False):
                        if body:
                            try:
                                result = json.loads(body)
                                if isinstance(result, list):
                                    record["rows"] = len(result)
                                elif result["error"]["code"] == "VALIDATION_ERROR":
                                    record["code"] = "VALIDATION_ERROR"
                                    if scope.get("review.empty_body"):
                                        # Only the verified empty object is retained, never local payloads.
                                        record.update(empty_object=True, request_body={})
                            except (ValueError, KeyError, TypeError):
                                pass
                        self.counter += 1
                        self.records.append(dict(record, seq=self.counter, time=datetime.now(UTC).isoformat()))
                await destination(message)
            send = logged
        if not origin or origin in self.local:
            return await self.app(scope, receive, send)
        method = request.headers.get("access-control-request-method") if request.method == "OPTIONS" else request.method
        path = scope["path"]
        readable = path in {"/", "/openapi.json", "/api/v1/health", "/api/v1/patrol/plan"} or path.startswith("/assets/")
        checkable = path in {"/api/v1/patrol/plan", "/api/v1/sectors/ingest"}
        if (method in {"GET", "HEAD"} and readable) or (method == "POST" and checkable):
            return await self.public(scope, receive, send)
        return await PlainTextResponse("Local use only", 403)(scope, receive, send)


def create_review_app():
    from app.main import app
    root = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    web = FastAPI(openapi_url=None)
    if (root / "index.html").is_file():
        web.mount("/assets", StaticFiles(directory=root / "assets"))

        @web.get("/")
        def studio():
            return FileResponse(root / "index.html", headers={"Cache-Control": "no-store"})
    web.mount("/", app)
    return ReviewAccess(web)
