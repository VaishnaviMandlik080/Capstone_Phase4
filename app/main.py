from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import REPOSITORY_BACKEND
from app.db.collections import ensure_indexes
from app.db.mongo import close_mongo_client, get_db
from app.routes.alerts import router as alerts_router
from app.routes.devices import router as devices_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        if REPOSITORY_BACKEND == "mongo":
            ensure_indexes(get_db())
        yield
    finally:
        if REPOSITORY_BACKEND == "mongo":
            close_mongo_client()
        elif REPOSITORY_BACKEND == "mysql":
            from app.db.session import engine

            engine.dispose()


app = FastAPI(title="NetPulse", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(devices_router, prefix="/devices", tags=["devices"])
app.include_router(alerts_router, tags=["alerts"])


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok"}
