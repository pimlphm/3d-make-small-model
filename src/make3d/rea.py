"""Execute model-proposed scenes through a real REA state environment."""

import json
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import ProxyHandler, Request, build_opener
import uuid

from .ollama import generate_scene
from .scene import export_scene, validate_scene


class REAClient:
    def __init__(self, endpoint):
        parsed = urlparse(endpoint)
        if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            raise ValueError("Use a local HTTP REA environment endpoint.")
        self.endpoint = endpoint.rstrip("/")
        self.opener = build_opener(ProxyHandler({}))
        self.session_id = None
        self.sequence = 0
        self.trace = []
        self.rpc("/mcp", "initialize", {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "3d-make-model", "version": "0.1.0"},
        })
        self.rpc("/mcp", "notifications/initialized", notification=True)
        names = {tool["name"] for tool in self.rpc("/mcp", "tools/list", {})["tools"]}
        if not {"get_objects", "post_objects", "delete_objects_by_uuid"} <= names:
            raise RuntimeError("The REA capture must expose state-backed read, create and delete tools.")

    def rpc(self, path, method, params=None, *, notification=False):
        self.sequence += 1
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        if not notification:
            payload["id"] = self.sequence
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.session_id and path == "/mcp":
            headers["Mcp-Session-Id"] = self.session_id
        request = Request(self.endpoint + path, method="POST",
                          data=json.dumps(payload).encode(), headers=headers)
        with self.opener.open(request, timeout=30) as response:
            self.session_id = response.headers.get("Mcp-Session-Id", self.session_id)
            text = response.read().decode()
        if not text:
            return None
        if text.startswith(("event:", "data:")):
            text = [line[5:].strip() for line in text.splitlines() if line.startswith("data:")][-1]
        reply = json.loads(text)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply.get("result")

    def tool(self, name, arguments):
        result = self.rpc("/mcp", "tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise RuntimeError(result)
        value = result.get("structuredContent")
        if value is None:
            value = json.loads(result["content"][0]["text"])
        if value.get("state", {}).get("source") != "state" or value.get("status") != 200:
            raise RuntimeError("REA did not execute this operation against live modeled state.")
        self.trace.append({"tool": name, "arguments": arguments, "result": value})
        return value["body"]


def practice(prompt, output, model="make3d:9b-q4", endpoint=None, rea_endpoint="http://127.0.0.1:8767"):
    scene, metrics = generate_scene(prompt, model=model, endpoint=endpoint, with_plan=True)
    client = REAClient(rea_endpoint)
    client.rpc("/agentenv", "data/reset", {})
    try:
        initial = client.tool("get_objects", {})
        for obj in initial:
            client.tool("delete_objects_by_uuid", {"uuid": obj["id"]})
        for obj in scene["objects"]:
            client.tool("post_objects", {"body": obj})
        actual = client.tool("get_objects", {})
        actual_scene = validate_scene({"objects": [
            {key: obj[key] for key in ["name", "type", "position", "scale", "color"]}
            for obj in actual
        ]})
        ordered = lambda value: sorted(value["objects"], key=lambda obj: obj["name"])
        if ordered(scene) != ordered(actual_scene):
            raise RuntimeError("REA readback differs from the model-proposed scene.")
        files = export_scene(actual_scene, output)
    finally:
        client.rpc("/agentenv", "data/reset", {})
    receipt = {
        "model": model, "prompt": prompt, "public_plan": metrics["construction_plan"],
        "model_metrics": metrics, "rea_endpoint": rea_endpoint,
        "readback_verified": True, "reset_completed": True, "weights_updated": False,
        "files": files, "tool_trace": client.trace,
    }
    path = Path(output) / ("practice-" + uuid.uuid4().hex + ".json")
    path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"files": files, "receipt": str(path), "readback_verified": True}
