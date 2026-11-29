"""Forward rendered labels to an external label printer bridge."""

import logging

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from spoolman import env

from .models import Message

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/print",
    tags=["print"],
)

# ruff: noqa: D103

#: Largest label PNG accepted. A 4x6 inch label at 300 dpi is ~2.2 MP; even an
#: uncompressed-looking PNG of that stays well under this.
MAX_LABEL_BYTES = 4 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
#: The bridge talks to the printer synchronously; give it time to finish one label.
FORWARD_TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class _RejectedError(Exception):
    """A request we answer with ``status`` and ``message`` instead of forwarding it."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _message(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"message": message})


async def _read_png(request: Request) -> bytes:
    """Read and sanity-check the request body: a PNG of at most MAX_LABEL_BYTES."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "image/png":
        raise _RejectedError(415, "Expected Content-Type: image/png.")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_LABEL_BYTES:
        raise _RejectedError(413, "Label image is too large.")
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > MAX_LABEL_BYTES:
            raise _RejectedError(413, "Label image is too large.")
    if not data.startswith(PNG_SIGNATURE):
        raise _RejectedError(422, "The request body is not a PNG image.")
    return bytes(data)


def _upstream_message(response: httpx.Response) -> str:
    """Pull a human-readable reason out of the bridge's error response."""
    try:
        body = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:300] if text else response.reason_phrase
    if isinstance(body, dict):
        for key in ("message", "error", "detail"):
            if isinstance(body.get(key), str):
                return body[key][:300]
    return response.reason_phrase


@router.post(
    "/label",
    name="Send a label to the label printer",
    description=(
        "Forward one rendered label (a PNG, sent as the raw request body with `Content-Type: image/png`) "
        "to the label printer bridge configured by `SPOOLMAN_LABEL_PRINT_URL`. The bridge is responsible "
        "for fitting the image to the loaded stock and printing it. Returns 404 when no bridge is configured. "
        "A 4xx answer from the bridge (wrong stock loaded, image rejected) is passed through with its message; "
        "anything else it answers, or failing to reach it, is a 502."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
    response_model=Message,
    responses={
        404: {"model": Message},
        413: {"model": Message},
        415: {"model": Message},
        422: {"model": Message},
        502: {"model": Message},
    },
)
async def print_label(request: Request) -> JSONResponse:
    target = env.get_label_print_url()
    if target is None:
        return _message(404, "Label printing is not configured (SPOOLMAN_LABEL_PRINT_URL).")
    try:
        data = await _read_png(request)
    except _RejectedError as exc:
        return _message(exc.status, exc.message)

    try:
        async with httpx.AsyncClient(timeout=FORWARD_TIMEOUT, follow_redirects=False) as client:
            response = await client.post(target, content=data, headers={"Content-Type": "image/png"})
    except httpx.HTTPError as exc:
        logger.warning("Label printer bridge unreachable: %s", exc)
        return _message(502, "Could not reach the label printer.")

    if response.is_success:
        logger.info("Sent a %d-byte label to the label printer.", len(data))
        return _message(200, "Label sent to the printer.")
    reason = _upstream_message(response)
    logger.warning("Label printer bridge answered %d: %s", response.status_code, reason)
    if 400 <= response.status_code < 500:  # noqa: PLR2004
        return _message(response.status_code, reason)
    return _message(502, f"The label printer failed: {reason}")
