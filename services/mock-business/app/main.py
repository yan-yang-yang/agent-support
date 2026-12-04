from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from .routes import router
from .store import SeedStore


def create_app(
    *,
    internal_token: str | None = None,
    seed_path: Path | None = None,
    maintenance_database: Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store = SeedStore(seed_path, maintenance_database) if seed_path else SeedStore.from_default_seed(maintenance_database)
        app.state.store = store
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="Umbrella Mock Business API", version="0.1.0", lifespan=lifespan)
    app.state.internal_token = internal_token or os.getenv(
        "MOCK_BUSINESS_INTERNAL_TOKEN",
        "dev-internal-token",
    )
    app.include_router(router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "umbrella-mock-business"}

    return app


database_path = os.getenv("MOCK_BUSINESS_DATABASE_PATH")
app = create_app(maintenance_database=Path(database_path) if database_path else None)
