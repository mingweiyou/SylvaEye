import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import router
from app.core.config import get_settings
from app.core.errors import ApiError
from app.db.connection import get_connection
from app.db.migrations import initialize_database

settings = get_settings()
app = FastAPI(title=settings.app_name, version=settings.app_version)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    allow_private_network=True,
)


@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request.state.request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {"code": exc.code, "message": exc.message, "details": exc.details},
            "request_id": request.state.request_id,
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    if request.url.path.startswith("/api/v1/agent/"):
        return JSONResponse(status_code=422, content={
            "error":{"code":"VALIDATION_ERROR","message":"请检查指令、模型名称和连接设置","details":{}},
            "request_id": request.state.request_id,
        })
    return JSONResponse(
        status_code=422,
        content={
            "error": {"code": "VALIDATION_ERROR", "message": "请求参数校验失败", "details": {"errors": [{key: value for key, value in error.items() if key != "ctx"} for error in exc.errors()]}},
            "request_id": request.state.request_id,
        },
    )


def initialize_app_database() -> None:
    with get_connection(settings) as connection:
        initialize_database(connection)


initialize_app_database()
app.include_router(router, prefix=settings.api_prefix)
