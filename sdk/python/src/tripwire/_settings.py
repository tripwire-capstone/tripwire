"""Tripwire's settings, read from the environment."""

import os
import re
from dataclasses import dataclass

DEFAULT_HTTP_PORT = 443
DEFAULT_GRPC_PORT = 8443


class SettingsError(ValueError):
    """A setting is there but can't be used."""


@dataclass(frozen=True)
class Settings:
    url: str
    ingest_key: str
    http_port: int
    grpc_port: int


def read(environ=os.environ):
    """The settings, or None while the URL or the key is missing."""
    url = environ.get("TRIPWIRE_URL", "").strip().rstrip("/")
    key = environ.get("TRIPWIRE_INGEST_KEY", "").strip()
    if not url or not key:
        return None
    if re.search(r":\d+$", url):
        raise SettingsError("TRIPWIRE_URL has a port in it: put it in "
                            "TRIPWIRE_HTTP_PORT or TRIPWIRE_GRPC_PORT")
    return Settings(
        url=url,
        ingest_key=key,
        http_port=_port(environ, "TRIPWIRE_HTTP_PORT", DEFAULT_HTTP_PORT),
        grpc_port=_port(environ, "TRIPWIRE_GRPC_PORT", DEFAULT_GRPC_PORT),
    )


def _port(environ, name, default):
    value = environ.get(name, "").strip()
    if not value:
        return default
    if not value.isdigit() or not 0 < int(value) < 65536:
        raise SettingsError(f"{name} isn't a port: {value!r}")
    return int(value)
