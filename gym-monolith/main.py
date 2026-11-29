from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from database import Base, db_dependency, engine
from routers import attendance, billing, bookings, classes, composite, membership, users
from seed import seed_initial_data


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    if settings.SEED_DEMO_DATA or settings.BOOTSTRAP_ADMIN_EMAIL:
        seed_initial_data()
    yield


app = FastAPI(
    title="Gym Management Monolith",
    description="Unified Monolithic Backend for Gym Management System",
    version="1.0.0",
    lifespan=lifespan,
    swagger_ui_parameters={"persistAuthorization": True},
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
async def root():
    return {
        "message": "He Thong Quan Ly Gym (FastAPI Monolith)",
        "version": "1.0.0",
        "docs_url": "/docs",
        "health_url": "/health",
    }


@app.get("/health")
def health_check(db: db_dependency):
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return {"status": "UP", "mode": "monolith"}


# Mount routes at root AND /api to support existing clients and the frontend
for r in (
    users.public_router,
    users.router,
    users.auth_router,
    membership.router,
    classes.router,
    bookings.router,
    billing.public_router,
    billing.router,
    attendance.router,
    composite.router,
):
    app.include_router(r)
    app.include_router(r, prefix="/api", include_in_schema=False)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.ENVIRONMENT == "development")
