"""Structured scene generation through a locally configured Ollama server."""

import json
import os
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import ProxyHandler, Request, build_opener

from .scene import validate_scene


SYSTEM_PROMPT = (
    "Create a JSON 3D scene for the user's request. Output only JSON. "
    "Allowed primitives are box, sphere, cylinder. All dimensions in metres. "
    "Right handed XYZ with Z up. Scale is the full XYZ bounding-box extent, "
    "position is the object centre. Cylinder axis is Z. RGBA colors use 0..1. "
    "Name objects object_0, object_1 and so on in the order the user describes. "
    "Satisfy the requested dimensions and relative placement. "
    "Use only objects, each with name, type, position, scale, color."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "objects": {
            "type": "array", "minItems": 1, "maxItems": 32,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "pattern": "^[A-Za-z0-9_-]{1,64}$"},
                    "type": {"type": "string", "enum": ["box", "sphere", "cylinder"]},
                    "position": {"type": "array", "minItems": 3, "maxItems": 3,
                                 "items": {"type": "number", "minimum": -10, "maximum": 10}},
                    "scale": {"type": "array", "minItems": 3, "maxItems": 3,
                              "items": {"type": "number", "minimum": 0.05, "maximum": 5}},
                    "color": {"type": "array", "minItems": 4, "maxItems": 4,
                              "items": {"type": "number", "minimum": 0, "maximum": 1}},
                },
                "required": ["name", "type", "position", "scale", "color"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["objects"], "additionalProperties": False,
}


def generate_scene(prompt, *, endpoint=None, model="make3d:9b-q4", seed=0, temperature=0.15, with_plan=False):
    endpoint = (endpoint or os.environ.get("MAKE3D_OLLAMA_URL", "http://127.0.0.1:11435")).rstrip("/")
    parsed = urlparse(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("The model endpoint must be a local HTTP Ollama service.")
    output_schema = SCHEMA
    system_prompt = SYSTEM_PROMPT
    if with_plan:
        output_schema = {
            "type": "object", "required": ["scene", "plan"], "additionalProperties": False,
            "properties": {
                "scene": SCHEMA,
                "plan": {"type": "array", "minItems": 1, "maxItems": 5,
                         "items": {"type": "string", "maxLength": 200}},
            },
        }
        system_prompt += (
            " Wrap the result in {scene: ..., plan: [...]} and provide a brief, "
            "public construction plan describing object placement and dimensions."
        )
    request_data = {
        "model": model, "stream": False, "think": False, "keep_alive": "5m",
        "format": output_schema,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "options": {"num_ctx": 4096, "num_predict": 1800,
                    "temperature": temperature, "seed": seed},
    }
    request = Request(endpoint + "/api/chat", method="POST",
                      data=json.dumps(request_data).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    opener = build_opener(ProxyHandler({}))
    try:
        with opener.open(request, timeout=300) as response:
            reply = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Ollama HTTP {error.code}: {error.read(2048).decode(errors='replace')}") from error
    if not reply.get("done") or reply.get("done_reason") == "length":
        raise RuntimeError("The model did not finish its scene. Shorten the request or increase its token budget.")
    result = json.loads(reply["message"]["content"])
    scene = validate_scene(result["scene"] if with_plan else result)
    metrics = {key: reply.get(key) for key in ["model", "eval_count", "eval_duration", "total_duration"]}
    if with_plan:
        plan = result.get("plan")
        if not isinstance(plan, list) or not 1 <= len(plan) <= 5 or any(
            not isinstance(step, str) or not step.strip() or len(step) > 200 for step in plan
        ):
            raise ValueError("The model returned an invalid public construction plan.")
        metrics["construction_plan"] = plan
    return scene, metrics
