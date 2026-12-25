"""OpenAI-compatible image generation for declared model endpoints."""
from __future__ import annotations

import base64
import json
import os
import struct
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from llm_kit.registry.model_endpoints import EndpointEntry
from llm_kit.registry.api_key import get_api_key


class ImageGenerationError(RuntimeError):
    """An image request or returned PNG did not satisfy the generation contract."""


def generate_image(
    entry: EndpointEntry, prompt: str, output: Path, *, width: int = 1024,
    height: int = 1024, seed: int | None = None, timeout: float = 600,
) -> dict[str, Any]:
    """Generate one PNG through an image endpoint and atomically write it.

    Args: ``entry`` is an image transport; ``prompt`` is the text prompt;
    ``output`` is the destination; dimensions must be positive multiples of 16;
    ``seed`` is optional; ``timeout`` is the HTTP timeout in seconds.
    Returns: metadata used by the CLI completion envelope.
    Raises: ``ImageGenerationError`` for invalid input, transport/API failures,
    malformed responses or a PNG whose dimensions do not match the request.
    """
    if entry.kind != "transport" or entry.output != "image":
        raise ImageGenerationError(f"endpoint {entry.id!r} is not configured for image output")
    if width <= 0 or height <= 0 or width % 16 or height % 16:
        raise ImageGenerationError("width and height must be positive multiples of 16")
    if timeout <= 0:
        raise ImageGenerationError("timeout must be positive")
    body: dict[str, Any] = {"model": entry.model, "prompt": prompt, "size": f"{width}x{height}", "n": 1}
    if seed is not None:
        if entry.seed_style == "sd_cpp":
            body["prompt"] = f'{prompt} <sd_cpp_extra_args>{{"seed":{seed}}}</sd_cpp_extra_args>'
        else:
            body["seed"] = seed
    url = entry.base_url.rstrip("/") + "/images/generations"
    headers = {"Content-Type": "application/json"}
    if entry.key_env is not None:
        key = get_api_key(
            endpoint=entry.id,
            resolved={"key_env": entry.key_env, "key_file": entry.key_file},
        ).key
        if not key:
            raise RuntimeError(
                f"No API key found for endpoint '{entry.id}'. Set {entry.key_env} "
                f"or run `llm-kit account set-key --endpoint {entry.id}`."
            )
        headers["Authorization"] = f"Bearer {key}"
    request = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    started = time.monotonic()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace").strip()
        raise ImageGenerationError(detail or f"image server returned HTTP {exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise ImageGenerationError(f"image request failed: {exc}") from exc
    try:
        encoded = payload["data"][0]["b64_json"]
        png = base64.b64decode(encoded, validate=True)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ImageGenerationError("image server response has no valid data[0].b64_json") from exc
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ImageGenerationError("image server did not return a PNG")
    actual = struct.unpack(">2I", png[16:24])
    if actual != (width, height):
        raise ImageGenerationError(f"image size {actual[0]}x{actual[1]} does not match requested {width}x{height}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
        temporary = Path(temporary_name)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(png)
        os.replace(temporary, output)
    except OSError as exc:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        raise ImageGenerationError(f"cannot write image output {output}: {exc}") from exc
    return {"width": width, "height": height, "wall_ms": round((time.monotonic() - started) * 1000), "output": str(output.resolve())}


__all__ = ["ImageGenerationError", "generate_image"]
