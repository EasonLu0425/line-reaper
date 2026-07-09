"""FastAPI application entrypoint."""

from fastapi import FastAPI

from app.api import health, webhook

app = FastAPI(title="line-reaper")
app.include_router(health.router)
app.include_router(webhook.router)
