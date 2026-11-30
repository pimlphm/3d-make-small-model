"""Record real local scene operations, including their response bodies, as HAR."""

from datetime import datetime, timezone
import json
from pathlib import Path
import time
from urllib.parse import urlparse
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener


def record_session(endpoint, output):
    parsed = urlparse(endpoint)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Record only the local demonstration service.")
    opener = build_opener(ProxyHandler({}))
    entries = []

    def call(method, path, payload=None, *, record=True, expected_status=200):
        start = time.perf_counter()
        started_at = datetime.now(timezone.utc).isoformat()
        encoded = json.dumps(payload).encode() if payload is not None else None
        request = Request(endpoint.rstrip("/") + path, data=encoded, method=method,
                          headers={"Content-Type": "application/json"})
        try:
            response = opener.open(request, timeout=20)
        except HTTPError as failure:
            response = failure
        with response:
            if response.status != expected_status:
                raise RuntimeError(f"Unexpected API status {response.status} for {method} {path}")
            data = response.read()
            reply = {"status": response.status, "statusText": response.reason, "httpVersion": "HTTP/1.1",
                     "headers": [{"name": "Content-Type", "value": "application/json"}], "cookies": [],
                     "content": {"size": len(data), "mimeType": "application/json", "text": data.decode()},
                     "redirectURL": "", "headersSize": -1, "bodySize": len(data)}
        req = {"method": method, "url": request.full_url, "httpVersion": "HTTP/1.1", "headers": [],
               "queryString": [], "cookies": [], "headersSize": -1, "bodySize": len(encoded or b"")}
        if payload is not None:
            req["postData"] = {"mimeType": "application/json", "text": encoded.decode()}
        elapsed = (time.perf_counter() - start) * 1000
        if record:
            entries.append({"startedDateTime": started_at, "time": elapsed,
                            "request": req, "response": reply, "cache": {},
                            "timings": {"send": 0, "wait": elapsed, "receive": 0}})
        return json.loads(data)

    def read_all(paths):
        call("GET", "/api/objects")
        for path in paths:
            call("GET", path)

    base_spec = {"name": "base", "type": "box", "position": [0, 0, 0],
                 "scale": [2, 2, 0.2], "color": [0.2, 0.4, 0.9, 1]}
    pillar_spec = {"name": "pillar", "type": "cylinder", "position": [0, 0, 2],
                   "scale": [0.4, 0.4, 1.5], "color": [0.9, 0.2, 0.1, 1]}
    call("POST", "/api/reset", {}, record=False)
    try:
        base = call("POST", "/api/objects", base_spec, record=False)
        pillar = call("POST", "/api/objects", pillar_spec, record=False)
        base_path = "/api/objects/" + base["id"]
        pillar_path = "/api/objects/" + pillar["id"]
        # Initialize every recorded entity view before demonstrating mutations.
        read_all([base_path, pillar_path])
        call("DELETE", pillar_path, {})
        call("GET", pillar_path, expected_status=404)
        read_all([base_path])
        call("POST", "/api/objects", pillar_spec)
        read_all([base_path, pillar_path])
        call("PATCH", base_path, {"position": [0, 0, 1]})
        read_all([base_path, pillar_path])
        call("DELETE", base_path, {})
        call("GET", base_path, expected_status=404)
        read_all([pillar_path])
    finally:
        call("POST", "/api/reset", {}, record=False)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"log": {"version": "1.2", "creator": {"name": "3D Make", "version": "0.1.0"},
                                         "entries": entries}}, indent=2), encoding="utf-8")
    return str(output)
