from __future__ import annotations

from furniture_ai.api import app
from furniture_ai.api_v2 import router as api_v2_router
from furniture_ai.studio.api import router as studio_router
from furniture_ai.studio.api import web_router as studio_web_router

app.include_router(api_v2_router)
app.include_router(studio_router)
app.include_router(studio_web_router)

__all__ = ["app"]
