"""ASGI entry point for the emergency API."""

from __future__ import annotations

from .api import create_app
from .config import get_settings

app = create_app(settings=get_settings())
