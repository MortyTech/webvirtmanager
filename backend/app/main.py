"""
FastAPI application entrypoint.

Wires together:
  - auth middleware + login routes ([auth] mode = oidc | local | none)
  - the /api/* REST routes
  - the /vnc/ws/{token} WebSocket-to-VNC proxy
  - static SPA serving (compiled React frontend)
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles


class _ImmutableStatic(StaticFiles):
    """Vite asset files have a content hash in their name: cache them for good."""

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code == 200:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

from .auth import AuthMiddleware, mount_auth_routes, mount_me_route, reset_client
from .config import get_config, reload_config
from .host_admin import router as admin_router
from .routes import router as api_router
from .vnc_proxy import router as vnc_router, start_reaper, _gc_sessions

STATIC_DIR = os.environ.get("STATIC_DIR", str(Path(__file__).resolve().parent.parent / "static"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    host_summary = ", ".join(
        f"{name}({h.transport}/{h.auth_type})" for name, h in cfg.hosts.items()
    ) or "(none)"
    print(
        f"[webvirt] config loaded from {cfg.path} | "
        f"auth.mode={cfg.auth.mode} (from {cfg.auth.source}) | vnc.mode={cfg.vnc.mode} | "
        f"hosts: {host_summary}",
        flush=True,
    )
    # Load per-host key_files into an ssh-agent for the qemu+ssh libvirt
    # connections (no-op if no host specifies a key_file).
    from . import ssh_agent
    ssh_agent.maybe_start_agent(cfg.hosts)
    if cfg.auth.source.startswith("legacy"):
        print(
            "[webvirt] WARNING: auth mode was taken from the legacy "
            f"{cfg.auth.source.replace('legacy ', '')} setting. Add '[auth] mode = "
            f"{cfg.auth.mode}' to config.ini (or set AUTH_MODE); the legacy setting "
            "will be removed in a future version.",
            flush=True,
        )
    if cfg.auth.mode == "none":
        print(
            "[webvirt] WARNING: auth.mode=none — the dashboard has NO authentication. "
            "Only expose it on a trusted network.",
            flush=True,
        )
    start_reaper()
    # Optional SIGHUP reload (best-effort; uvicorn may own signals in some setups)
    try:
        import signal

        def _hup(*_):
            print("[webvirt] SIGHUP received, reloading config", flush=True)
            reload_config()
            reset_client()
            from . import ssh_agent as _sa
            _sa.maybe_start_agent(get_config().hosts)

        signal.signal(signal.SIGHUP, _hup)
    except Exception:
        pass
    yield
    # shutdown
    from . import libvirt_api as lv
    lv.close_pool()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Webvirt",
        description="web virt-manager — libvirt over qemu+ssh, noVNC console, OIDC auth",
        version="1.0.0",
        lifespan=lifespan,
    )

    cfg = get_config()

    # /api/me is always available so the frontend can detect auth mode.
    mount_me_route(app)

    # Auth middleware + login routes are always registered; they check the
    # current [auth] mode on every request (so a config reload takes effect).
    app.add_middleware(AuthMiddleware)
    mount_auth_routes(app)

    app.include_router(api_router)
    app.include_router(admin_router)
    app.include_router(vnc_router)

    # Static SPA assets (Vite build output → dist/assets, copied into STATIC_DIR)
    assets_dir = Path(STATIC_DIR) / "assets"
    if assets_dir.exists():
        app.mount("/assets", _ImmutableStatic(directory=str(assets_dir)), name="assets")

    index_html = Path(STATIC_DIR) / "index.html"

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        c = get_config()
        return {"status": "ok"}

    # SPA fallback: serve index.html for any non-API browser route.
    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path.startswith("vnc/"):
            return JSONResponse({"detail": "not found"}, status_code=404)
        if index_html.exists():
            # Always revalidate the page, so a new deploy is picked up at once
            # (it points at the new hashed asset files).
            return FileResponse(str(index_html), media_type="text/html",
                                headers={"Cache-Control": "no-cache"})
        # Dev fallback when no frontend build is present.
        return JSONResponse(
            {
                "detail": "frontend build not found. Build the React app (frontend/) and "
                "copy its dist/ into STATIC_DIR (default ./static).",
                "static_dir": STATIC_DIR,
                "auth_mode": get_config().auth.mode,
            },
            status_code=200,
        )

    return app


app = create_app()
