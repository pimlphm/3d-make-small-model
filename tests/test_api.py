import json
from threading import Thread
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from make3d.recording import record_session
from make3d.server import create_server


def test_recording_and_failed_mutation_preserve_state(tmp_path):
    server = create_server(tmp_path, 0)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    endpoint = f"http://127.0.0.1:{server.server_port}"
    opener = build_opener(ProxyHandler({}))
    try:
        recording = record_session(endpoint, tmp_path / "session.har")
        entries = json.loads((tmp_path / "session.har").read_text())["log"]["entries"]
        assert len(entries) >= 15
        assert entries[0]["request"]["method"] == "GET"
        initial = json.loads(entries[0]["response"]["content"]["text"])
        assert initial[0]["name"] == "base" and len(initial[0]["id"]) == 36
        assert all(entry["response"]["content"]["text"] for entry in entries)
        invalid = {"name": "invalid", "type": "box", "position": [0, 0, 0],
                   "scale": [-1, 1, 1], "color": [1, 0, 0, 1]}
        with pytest.raises(HTTPError) as failure:
            opener.open(Request(endpoint + "/api/objects", data=json.dumps(invalid).encode(), method="POST"))
        assert failure.value.code == 400
        with opener.open(endpoint + "/api/scene") as response:
            assert json.load(response) == {"objects": []}
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
