from __future__ import annotations

import mimetypes
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

mimetypes.add_type("image/webp", ".webp")

from .api.cognitive_routes import router as cognitive_router
from .api.llm_routes import router as llm_router, workbuddy_router
from .api.map_routes import router as map_router
from .api.sim_routes import router as sim_router
from .api.tts_routes import router as tts_router

app = FastAPI(
    title="沧澜域 · LLM 国战沙盘推演 API",
    version="1.8.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _no_cache_index_html(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response

app.include_router(map_router)
app.include_router(sim_router)
app.include_router(llm_router)
app.include_router(workbuddy_router)
app.include_router(cognitive_router)
app.include_router(tts_router)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "stage": "M4"}


_FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _FRONTEND_DIST.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="frontend")
