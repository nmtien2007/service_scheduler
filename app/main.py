import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.v1.routes import router
from app.config import Settings
from app.container import Container
from app.db.migrate import migrate
from app.db.seed import is_empty, seed
from app.db.session import close_all, session_scope
from app.errors import AppError
from app.timeutil import Clock, utcnow


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


def _prepare_db(settings: Settings) -> None:
    migrate(settings.database_path)  # must succeed before the app serves traffic
    if settings.seed_on_startup:
        with session_scope(settings.database_path, write=True) as session:
            if is_empty(session):
                seed(session)


def create_app(settings: Settings | None = None, clock: Clock = utcnow, notifier=None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(_prepare_db, settings)
        container = Container(settings, clock, notifier)
        app.state.container = container
        await container.booking.recover()
        try:
            yield
        finally:
            await container.queue.join()  # let in-flight Saga work finish before closing DB
            await container.queue.close()
            close_all(settings.database_path)

    app = FastAPI(title="Service Scheduler", lifespan=lifespan)
    app.include_router(router)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError):
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        first = exc.errors()[0]
        loc = ".".join(str(p) for p in first["loc"] if p != "body")
        return _error(422, "VALIDATION_ERROR", f"{loc}: {first['msg']}")

    return app


app = create_app()
