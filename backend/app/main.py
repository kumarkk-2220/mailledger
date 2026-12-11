from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api import routes_accounts, routes_auth, routes_misc, routes_statements, routes_transactions
from app.core.config import get_settings
from app.core.logging import setup_logging
from app.db.session import get_engine


def create_app() -> FastAPI:
    setup_logging()
    settings = get_settings()
    app = FastAPI(title=f"{settings.app.name} API", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
    if settings.app.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.app.cors_origins, allow_credentials=True,
                           allow_methods=["*"], allow_headers=["*"])

    @app.middleware("http")
    async def csrf_guard(request: Request, call_next):
        # Cookie auth + SameSite=Lax; additionally require JSON (or no body) on state-changing calls so
        # cross-site HTML forms can never trigger them.
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.url.path.startswith("/api/"):
            ctype = request.headers.get("content-type", "")
            has_body = request.headers.get("content-length", "0") not in ("", "0")
            if has_body and not ctype.startswith("application/json"):
                return JSONResponse({"detail": "JSON body required"}, status_code=415)
        return await call_next(request)

    for r in (routes_auth.router, routes_accounts.router, routes_transactions.router, routes_statements.router,
              routes_misc.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
