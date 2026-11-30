"""A resettable local scene API, suitable for REA recording and replay."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, uuid5

from .scene import export_scene, validate_scene


def create_server(output_dir, port=8766):
    output_dir = Path(output_dir).resolve()
    lock = RLock()
    state = {"objects": []}

    def entity(obj):
        return {"id": str(uuid5(NAMESPACE_URL, "make3d:" + obj["name"])), **obj}

    def find_object(objects, identifier):
        return next((obj for obj in objects
                     if obj["name"] == identifier or entity(obj)["id"] == identifier), None)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, value):
            payload = json.dumps(value, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def body(self):
            size = int(self.headers.get("Content-Length", 0))
            if size < 0 or size > 128_000:
                raise ValueError("Request exceeds the 128 KB body limit.")
            return json.loads(self.rfile.read(size)) if size else {}

        def do_GET(self):
            with lock:
                if self.path == "/api/scene":
                    self.respond(200, state)
                elif self.path == "/api/objects":
                    self.respond(200, [entity(obj) for obj in state["objects"]])
                elif self.path.startswith("/api/objects/"):
                    name = self.path.removeprefix("/api/objects/")
                    obj = find_object(state["objects"], name)
                    if obj:
                        self.respond(200, entity(obj))
                    else:
                        self.respond(404, {"error": "Object does not exist"})
                elif self.path == "/health":
                    self.respond(200, {"status": "ok", "objects": len(state["objects"])})
                else:
                    self.respond(404, {"error": "Unknown route"})

        def mutate(self):
            with lock:
                try:
                    path = urlparse(self.path).path
                    body = self.body()
                    candidate = json.loads(json.dumps(state))
                    response_value = None
                    if self.command == "POST" and path == "/api/reset":
                        candidate = {"objects": []}
                    elif self.command == "POST" and path == "/api/objects":
                        candidate["objects"].append(body)
                        response_value = entity(body)
                    elif self.command in {"PATCH", "DELETE"} and path.startswith("/api/objects/"):
                        name = path.removeprefix("/api/objects/")
                        target = find_object(candidate["objects"], name)
                        if target is None:
                            self.respond(404, {"error": "Object does not exist"})
                            return
                        if self.command == "PATCH":
                            if "name" in body and body["name"] != target["name"]:
                                raise ValueError("Renaming is a separate remove/add operation.")
                            target.update(body)
                            response_value = entity(target)
                        else:
                            candidate["objects"].remove(target)
                            response_value = entity(target)
                    elif self.command == "PUT" and path == "/api/scene":
                        candidate = body
                    elif self.command == "POST" and path == "/api/export":
                        self.respond(200, export_scene(state, output_dir))
                        return
                    else:
                        self.respond(404, {"error": "Unknown route"})
                        return
                    candidate = validate_scene(candidate)
                    state.clear()
                    state.update(candidate)
                    self.respond(200, state if response_value is None else response_value)
                except (ValueError, KeyError, TypeError) as error:
                    self.respond(400, {"error": str(error)})

        do_POST = mutate
        do_PUT = mutate
        do_PATCH = mutate
        do_DELETE = mutate

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(output_dir, port):
    server = create_server(output_dir, port)
    print(f"Scene API listening on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
