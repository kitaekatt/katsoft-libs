from __future__ import annotations

import base64
import json
import struct
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import jsonschema
from pathlib import Path

import pytest

from llm_kit.cli import main
from llm_kit.registry.model_endpoints import load_endpoint_registry


def _png(width: int, height: int) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        body = kind + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body))
    pixels = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">2I5B", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


@pytest.fixture
def image_server(monkeypatch, tmp_path):
    seen = []
    auth_headers = []
    response = {"data": [{"b64_json": base64.b64encode(_png(32, 48)).decode()}]}
    behavior = {"status": 200, "error": "server says no"}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            auth_headers.append(self.headers.get("Authorization"))
            self.send_response(behavior["status"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write((behavior["error"] if behavior["status"] != 200 else json.dumps(response)).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    registry = tmp_path / "model-endpoints.yaml"
    registry.write_text(
        "version: 1\nmodels:\n"
        f"  pic:\n    name: Test Artist\n    base_url: http://127.0.0.1:{server.server_port}/v1\n"
        "    model: test-image\n    output: image\n    seed_style: sd_cpp\n"
        "    billing: {mode: unmetered, owner: self}\n"
        "  text:\n    base_url: http://127.0.0.1:9/v1\n    model: text-model\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MODEL_ENDPOINTS_REGISTRY", str(registry))
    yield seen, response, registry, behavior, auth_headers
    server.shutdown()
    thread.join()
    server.server_close()


def test_registry_parses_image_output_and_seed_style(image_server):
    registry = load_endpoint_registry()
    assert registry.entries["pic"].output == "image"
    assert registry.entries["pic"].seed_style == "sd_cpp"
    assert registry.entries["text"].output == "text"


def test_generate_sends_sd_cpp_seed_and_writes_png(image_server, tmp_path, capsys):
    seen, _, _, _, _ = image_server
    output = tmp_path / "generated.png"
    assert main(["image", "generate", "--model", "pic", "--prompt", "a landscape",
                 "--output", str(output), "--width", "32", "--height", "48", "--seed", "7"]) == 0
    request = seen[0]
    schema = json.loads((Path(__file__).resolve().parents[2] / "packages/katsoft-llm-kit/src/llm_kit/schema/formats/image_generation_request.v1.json").read_text())
    jsonschema.validate(request, schema)
    assert request["size"] == "32x48" and request["n"] == 1
    assert "seed" not in request
    assert '<sd_cpp_extra_args>{"seed":7}</sd_cpp_extra_args>' in request["prompt"]
    assert output.read_bytes()[16:24] == struct.pack(">2I", 32, 48)
    assert json.loads(capsys.readouterr().out)["status"] == "completed"


def test_generate_sends_declared_endpoint_key_as_bearer(image_server, tmp_path, monkeypatch):
    seen, _, registry, _, auth_headers = image_server
    registry.write_text(registry.read_text().replace("output: image", "output: image\n    key_env: IMAGE_TEST_KEY"), encoding="utf-8")
    monkeypatch.setenv("IMAGE_TEST_KEY", "image-secret")
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(tmp_path / "key.png"),
                 "--width", "32", "--height", "48"]) == 0
    assert seen and seen[0]["size"] == "32x48"
    assert auth_headers == ["Bearer image-secret"]


def test_generate_fails_when_declared_endpoint_key_is_missing(image_server, tmp_path, monkeypatch, capsys):
    _, _, registry, _, auth_headers = image_server
    registry.write_text(registry.read_text().replace("output: image", "output: image\n    key_env: IMAGE_TEST_KEY"), encoding="utf-8")
    monkeypatch.delenv("IMAGE_TEST_KEY", raising=False)
    monkeypatch.setattr("llm_kit.adapters.image_generation.get_api_key", lambda **_kwargs: type("Lookup", (), {"key": None})())
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(tmp_path / "missing.png"),
                 "--width", "32", "--height", "48"]) == 1
    assert auth_headers == []
    assert "IMAGE_TEST_KEY" in capsys.readouterr().err


def test_generate_reads_endpoint_key_file(image_server, tmp_path, monkeypatch):
    _, _, registry, _, auth_headers = image_server
    key_file = tmp_path / "image-key"
    key_file.write_text("file-secret\n", encoding="utf-8")
    registry.write_text(
        registry.read_text().replace("output: image", f"output: image\n    key_env: IMAGE_TEST_KEY\n    key_file: {key_file}"),
        encoding="utf-8",
    )
    monkeypatch.delenv("IMAGE_TEST_KEY", raising=False)
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(tmp_path / "file.png"),
                 "--width", "32", "--height", "48"]) == 0
    assert auth_headers == ["Bearer file-secret"]


def test_registry_rejects_image_entry_with_routing(image_server):
    _, _, registry_path, _, _ = image_server
    registry_path.write_text(
        "version: 1\nmodels:\n  pic:\n    base_url: http://127.0.0.1:9/v1\n"
        "    model: test-image\n    output: image\n    routing: {group: image-group}\n",
        encoding="utf-8",
    )
    registry = load_endpoint_registry()
    assert "pic" not in registry.entries
    assert any("image" in note and "routing" in note for note in registry.notes)


def test_image_cli_reports_registry_error_without_traceback(image_server, monkeypatch, capsys):
    from llm_kit.registry.model_endpoints import EndpointRegistryError

    def fail_registry():
        raise EndpointRegistryError("broken image registry")

    monkeypatch.setattr("llm_kit.cli.image.load_endpoint_registry", fail_registry)
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(image_server[2].parent / "x.png")]) == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "broken image registry"
    assert "Traceback" not in captured.err


def test_generate_rejects_wrong_size_without_output(image_server, tmp_path, capsys):
    _, response, _, _, _ = image_server
    response["data"][0]["b64_json"] = base64.b64encode(_png(16, 16)).decode()
    output = tmp_path / "wrong.png"
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(output),
                 "--width", "32", "--height", "48"]) != 0
    assert not output.exists()
    assert "size" in capsys.readouterr().err.lower()


def test_dimensions_must_be_positive_multiples_of_16(image_server, tmp_path, capsys):
    seen, _, _, _, _ = image_server
    output = tmp_path / "invalid.png"
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(output),
                 "--width", "31", "--height", "48"]) != 0
    assert not output.exists() and not seen
    assert "multiples of 16" in capsys.readouterr().err


def test_top_level_seed_is_sent_in_request_body(image_server, tmp_path):
    seen, _, registry, _, _ = image_server
    registry.write_text(registry.read_text().replace("seed_style: sd_cpp", "seed_style: top-level"), encoding="utf-8")
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(tmp_path / "seed.png"),
                 "--width", "32", "--height", "48", "--seed", "9"]) == 0
    assert seen[0]["seed"] == 9 and seen[0]["prompt"] == "x"


def test_http_error_message_is_reported_without_output(image_server, tmp_path, capsys):
    _, _, _, behavior, _ = image_server
    behavior["status"] = 422
    output = tmp_path / "error.png"
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(output),
                 "--width", "32", "--height", "48"]) != 0
    assert not output.exists()
    assert "server says no" in capsys.readouterr().err


def test_image_generate_refuses_text_endpoint_before_request(image_server, tmp_path, capsys):
    seen, _, _, _, _ = image_server
    output = tmp_path / "text.png"
    assert main(["image", "generate", "--model", "text", "--prompt", "x", "--output", str(output)]) != 0
    assert not output.exists() and not seen
    assert "text" in capsys.readouterr().err.lower()


def test_completion_refuses_image_endpoint_before_request(image_server, capsys):
    seen, _, _, _, _ = image_server
    assert main(["completion", "complete", "--models", "pic", "--prompt", "x"]) != 0
    assert not seen
    assert "image output" in capsys.readouterr().err.lower()


def test_cost_consent_refusal_precedes_request(image_server, tmp_path, monkeypatch, capsys):
    seen, _, _, _, _ = image_server
    monkeypatch.setattr("llm_kit.cli.image.consent.policy", lambda: type("Policy", (), {"allows": lambda _self, _cost: False})())
    output = tmp_path / "refused.png"
    assert main(["image", "generate", "--model", "pic", "--prompt", "x", "--output", str(output),
                 "--width", "32", "--height", "48"]) != 0
    assert not output.exists() and not seen
    assert "cost consent" in capsys.readouterr().err

