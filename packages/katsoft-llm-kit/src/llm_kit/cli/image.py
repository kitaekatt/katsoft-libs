"""``llm-kit image``: generate a PNG from a configured image endpoint, an HTTP server or the Codex CLI."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from llm_kit.adapters.harness_auth import probe_harness_auth
from llm_kit.adapters.image_generation import generate_image
from llm_kit.registry import consent, cost
from llm_kit.registry.model_endpoints import HARNESS_KIND, EndpointRegistryError, load_endpoint_registry


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llm-kit image")
    commands = parser.add_subparsers(dest="cmd", required=True)
    generate = commands.add_parser("generate", help="Generate one PNG.")
    generate.add_argument("--model", required=True)
    prompts = generate.add_mutually_exclusive_group(required=True)
    prompts.add_argument("--prompt")
    prompts.add_argument("--prompt-file", type=Path)
    generate.add_argument("--output", required=True, type=Path)
    generate.add_argument("--width", type=int, default=1024)
    generate.add_argument("--height", type=int, default=1024)
    generate.add_argument("--seed", type=int, help="HTTP endpoints only.")
    generate.add_argument("--reference", action="append", type=Path, default=[], metavar="FILE",
                          help="A reference picture; repeat it for more (codex entries only, at most 5).")
    generate.add_argument("--timeout", type=float, default=600)
    return parser


def run(argv: list[str] | None = None) -> int:
    """Run image generation; errors go to stderr and return status 1."""
    args = _parser().parse_args(argv)
    try:
        registry = load_endpoint_registry()
        entry = registry.entries.get(args.model)
        if entry is None:
            raise ValueError(f"no configured model endpoint named {args.model!r}")
        if entry.output != "image":
            raise ValueError(f"endpoint {args.model!r} is configured for text output, not images")
        # A codex entry is subscription only on a proven ChatGPT login; any other login is metered.
        auth = probe_harness_auth([entry.harness or ""], cwd=Path.cwd()) if entry.kind == HARNESS_KIND else None
        verdict = cost.classify(entry, entries=registry.entries, harness_auth=auth)
        policy = consent.policy()
        if not policy.allows(verdict.cost_class):
            raise ValueError(f"cost consent does not allow {verdict.cost_class} endpoint {args.model!r}: {verdict.reason}")
        prompt = args.prompt if args.prompt is not None else args.prompt_file.read_text(encoding="utf-8")
        result = generate_image(entry, prompt, args.output, width=args.width, height=args.height,
                                seed=args.seed, timeout=args.timeout, references=args.reference)
        print(json.dumps({"protocol": 1, "kind": "image", "status": "completed", "endpoint": entry.id,
                          "name": entry.name, "model": entry.model, **result, "seed": args.seed}, separators=(",", ":")))
        return 0
    except (EndpointRegistryError, OSError, ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


__all__ = ["run"]
