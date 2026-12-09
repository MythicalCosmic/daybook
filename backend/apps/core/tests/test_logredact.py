"""No log line prints a Face ID terminal's token (or Telegram's launch data) in full: the helper,
Django's request log through the configured console handler, and gunicorn's access and error
logs (config/gunicorn.conf.py)."""

import importlib.util
import io
import logging
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings

from apps.core.logredact import RedactSecrets, redact

TOKEN = "AbCdEfGhIjKlMnOpQrStUvWx"


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        (
            f"POST /api/v1/devices/hik/{TOKEN}/ HTTP/1.1",
            "POST /api/v1/devices/hik/AbCd…/ HTTP/1.1",
        ),
        (f"Not Found: /api/v1/devices/hik/{TOKEN}/", "Not Found: /api/v1/devices/hik/AbCd…/"),
        (f"/api/v1/devices/hik/{TOKEN}", "/api/v1/devices/hik/AbCd…"),
        (f"/api/v1/devices/hik/{TOKEN}/?a=1", "/api/v1/devices/hik/AbCd…/?a=1"),
        ("/app/?initData=query_id%3DAAH&x=1", "/app/?initData=quer…&x=1"),
        ("/x/?a=1&hash=0123456789abcdef", "/x/?a=1&hash=0123…"),
        ("tgWebAppData=user%3D%7B%7D", "tgWebAppData=user…"),
        ("/api/v1/devices/hik/abc/", "/api/v1/devices/hik/abc/"),  # nothing worth cutting
        ("GET /api/v1/me/?page=2 HTTP/1.1", "GET /api/v1/me/?page=2 HTTP/1.1"),
        ("", ""),
    ],
)
def test_redact(text, clean):
    assert redact(text) == clean


def test_anything_but_text_is_left_alone():
    assert redact(None) is None and redact(12) == 12


def test_the_filter_cuts_a_path_given_as_an_argument():
    record = logging.LogRecord(
        "django.request",
        logging.WARNING,
        __file__,
        1,
        "Not Found: %s",
        (f"/api/v1/devices/hik/{TOKEN}/",),
        None,
    )
    assert RedactSecrets().filter(record) is True
    assert record.getMessage() == "Not Found: /api/v1/devices/hik/AbCd…/"


def test_the_console_handler_redacts(db, client):
    """Django logs every 4xx with its path: through the configured handler, the token is cut."""
    assert settings.LOGGING["handlers"]["console"]["filters"] == ["redact_secrets"]
    handler = next(
        item
        for item in logging.getLogger().handlers
        if any(isinstance(rule, RedactSecrets) for rule in item.filters)
    )
    stream = io.StringIO()
    previous = handler.setStream(stream)
    try:
        response = client.post(
            f"/api/v1/devices/hik/{TOKEN}/", data=b"{}", content_type="application/json"
        )
    finally:
        handler.setStream(previous)
    assert response.status_code == 404
    assert "/api/v1/devices/hik/AbCd…/" in stream.getvalue()
    assert TOKEN not in stream.getvalue()


def _gunicorn_config():
    path = Path(settings.BASE_DIR) / "config" / "gunicorn.conf.py"
    spec = importlib.util.spec_from_file_location("gunicorn_conf_for_tests", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gunicorn_logs_no_token():
    from gunicorn.config import Config

    conf = _gunicorn_config()
    assert conf.logger_class is conf.RedactingLogger
    logger = conf.RedactingLogger(Config())
    path = f"/api/v1/devices/hik/{TOKEN}/"
    environ = {
        "REQUEST_METHOD": "POST",
        "RAW_URI": path,
        "SERVER_PROTOCOL": "HTTP/1.1",
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "HTTP_REFERER": f"http://terminal{path}",
    }
    resp = SimpleNamespace(status="200 OK", headers=[], sent=2)
    req = SimpleNamespace(headers=[("HOST", "daybook.example")])
    atoms = logger.atoms(resp, req, environ, timedelta(milliseconds=12))
    assert atoms["r"] == "POST /api/v1/devices/hik/AbCd…/ HTTP/1.1"
    assert atoms["U"] == "/api/v1/devices/hik/AbCd…/"
    assert TOKEN not in str(atoms)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger.error_log.addHandler(handler)
    try:
        logger.error_log.error("Error handling request %s", path)
    finally:
        logger.error_log.removeHandler(handler)
    assert "AbCd…" in stream.getvalue() and TOKEN not in stream.getvalue()
