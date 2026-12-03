"""ASGI entry point used by the platform launch scripts."""

from .application import create_app


app = create_app()
