import logging

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from database import lifespan
from routers.moderation import router as moderation_router
from routers.prediction import router as prediction_router
from routers.simple_prediction import router as simple_prediction_router

logger = logging.getLogger(__name__)
app = FastAPI(lifespan=lifespan)
app.include_router(prediction_router)
app.include_router(simple_prediction_router)
app.include_router(moderation_router)


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content={"detail": jsonable_encoder(exc.errors())},
    )


@app.exception_handler(Exception)
async def internal_error_handler(request: Request, exc: Exception):
    logger.error("Request failed", exc_info=(type(exc), exc, exc.__traceback__))
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/")
async def root():
    return {"message": "Hello World"}
