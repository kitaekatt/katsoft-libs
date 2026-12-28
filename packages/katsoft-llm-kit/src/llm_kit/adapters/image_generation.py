"""Image generation for declared model endpoints: an OpenAI-compatible server, or the Codex CLI on its own login."""
from __future__ import annotations

import base64
import json
import os
import struct
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

from llm_kit.adapters.codex_image import MOST_REFERENCES, SERVICE_TIER, CodexImageError, make_picture
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointEntry
from llm_kit.registry.api_key import get_api_key
from llm_kit.registry.model_family import ModelResolutionError


class ImageGenerationError(RuntimeError):
    """An image request or returned PNG did not satisfy the generation contract.

    ``declined`` is the refusal, in Codex's words where it gave any, when Codex
    made no picture because the request was refused for safety, else ``None``.
    Only the Codex route sets it.
    """

    def __init__(self, message: str, *, declined: Optional[str] = None) -> None:
        super().__init__(message)
        self.declined = declined


def generate_image(
    entry: EndpointEntry, prompt: str, output: Path, *, width: int = 1024,
    height: int = 1024, seed: int | None = None, timeout: float = 600,
    references: Sequence[Path] = (), cwd: Optional[Path] = None,
    before_write: Callable[[], None] = lambda: None, service_tier: Optional[str] = SERVICE_TIER,
) -> dict[str, Any]:
    """Generate one PNG through an image endpoint and atomically write it.

    Args: ``entry`` is an entry with ``output: image``, a transport or a Codex
    harness; ``prompt`` is the text prompt; ``output`` is the destination;
    dimensions must be positive multiples of 16; ``seed`` is optional and only
    for a transport; ``timeout`` is the limit in seconds of the request or the
    Codex run; ``references`` are up to 5 reference pictures in order, only for
    Codex; ``cwd`` is the directory the Codex model catalogue is read in (default:
    the current one), and the run itself works in a folder of its own, where codex's
    tools read no file outside it but the system files codex needs;
    ``before_write`` is called once, when the picture is complete and about to
    move to ``output``. An exception before that move leaves ``output`` as it was
    and no temporary file. ``service_tier`` is the Codex service tier of a Codex
    run, sent when its model lists it (default ``ultrafast``; ``None`` sends none).
    Returns: metadata used by the CLI completion envelope. ``width`` and
    ``height`` are the size of the picture. A Codex run adds
    ``requested_width``, ``requested_height`` and the ``model`` it resolved:
    the image tool of Codex takes no size, so the two sizes can differ.
    Raises: ``ImageGenerationError`` for invalid input, transport/API failures,
    malformed responses, a transport's PNG whose dimensions do not match the
    request, a Codex run that made no picture, a codex older than 0.174.0, or a
    Codex entry whose model or effort is not in the Codex catalogue. Its ``declined`` tells a refusal for
    safety from the other failures. It checks no cost: a Codex run is on
    the subscription only when :func:`llm_kit.adapters.harness_auth.codex_auth`
    says so. An exception from outside (``KeyboardInterrupt``) ends the Codex
    process and removes the run's folders; signals are the caller's.
    """
    if entry.output != "image":
        raise ImageGenerationError(f"endpoint {entry.id!r} is not configured for image output")
    if width <= 0 or height <= 0 or width % 16 or height % 16:
        raise ImageGenerationError("width and height must be positive multiples of 16")
    if timeout <= 0:
        raise ImageGenerationError("timeout must be positive")
    if entry.kind == HARNESS_KIND:
        return _generate_with_codex(entry, prompt, output, width=width, height=height, seed=seed, timeout=timeout,
                                    references=references, cwd=cwd or Path.cwd(), before_write=before_write,
                                    service_tier=service_tier)
    if references:
        raise ImageGenerationError(f"endpoint {entry.id!r} takes no reference pictures; only a codex entry does")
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
    actual = _png_size(png, "image server")
    if actual != (width, height):
        raise ImageGenerationError(f"image size {actual[0]}x{actual[1]} does not match requested {width}x{height}")
    _write(png, output, before_write)
    return {"width": width, "height": height, "wall_ms": round((time.monotonic() - started) * 1000), "output": str(output.resolve())}


def _generate_with_codex(
    entry: EndpointEntry, prompt: str, output: Path, *, width: int, height: int, seed: int | None,
    timeout: float, references: Sequence[Path], cwd: Path, before_write: Callable[[], None],
    service_tier: Optional[str],
) -> dict[str, Any]:
    if seed is not None:
        raise ImageGenerationError(f"endpoint {entry.id!r} runs on codex, whose image tool takes no seed")
    if len(references) > MOST_REFERENCES:
        raise ImageGenerationError(f"codex takes at most {MOST_REFERENCES} reference pictures, not {len(references)}")
    attached = [Path(path).resolve() for path in references]
    for path in attached:
        if not path.is_file():
            raise ImageGenerationError(f"reference picture {path} is not a file")
    started = time.monotonic()
    try:
        png, model = make_picture(entry, prompt, width=width, height=height, references=attached,
                                  timeout=timeout, cwd=cwd.resolve(), service_tier=service_tier)
    except (CodexImageError, ModelResolutionError) as exc:
        raise ImageGenerationError(str(exc), declined=getattr(exc, "declined", None)) from exc
    actual = _png_size(png, "codex")
    _write(png, output, before_write)
    return {"width": actual[0], "height": actual[1], "requested_width": width, "requested_height": height,
            "model": model, "wall_ms": round((time.monotonic() - started) * 1000), "output": str(output.resolve())}


def _png_size(png: bytes, source: str) -> tuple[int, int]:
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ImageGenerationError(f"{source} did not return a PNG")
    width, height = struct.unpack(">2I", png[16:24])
    return width, height


def _write(png: bytes, output: Path, before_write: Callable[[], None]) -> None:
    """Write the picture in one step, so a failure or a stop leaves no part of a file."""
    output.parent.mkdir(parents=True, exist_ok=True)
    # Named before it exists, so an exception at any moment can still remove it.
    temporary = output.parent / f".{output.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(temporary, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            stream.write(png)
        before_write()
        os.replace(temporary, output)
    except OSError as exc:
        raise ImageGenerationError(f"cannot write image output {output}: {exc}") from exc
    finally:
        temporary.unlink(missing_ok=True)


__all__ = ["ImageGenerationError", "generate_image"]
