"""Import the original 9B GGUF and matching visual encoder into a local Ollama service.

Example: python scripts/enable_vision.py --language-gguf G:/3DMake/model/model.gguf
    --projector G:/3DMake/models/vision/mmproj.gguf --out G:/3DMake/runs/vision-setup

The language weights are unchanged. The visual encoder comes from a conversion of
the same source checkpoint, under Apache-2.0. This script infers capabilities from
the imported GGUFs; it does not force a vision capability flag.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


LANGUAGE_SHA256 = '8cf793a36e62fb078ac05c2e1bdb2121ff94736dccbede7cf81b76346e868949'
LANGUAGE_BYTES = 5629111584
PROJECTOR_REPO = 'Sakura721/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-GGUF'
PROJECTOR_REVISION = '5306fb4e901fa7aa8a4896b6e1d46f670164d595'
PROJECTOR_FILENAME = 'mmproj-DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic-f16.gguf'
PROJECTOR_SHA256 = 'f8d09a6d00ee3318c58f142a62a628346384a878d2f830f470a0483a49690a5e'
PROJECTOR_BYTES = 918167360
PROJECTOR_URL = f'https://huggingface.co/{PROJECTOR_REPO}/resolve/{PROJECTOR_REVISION}/{PROJECTOR_FILENAME}'


def verified_file(path, expected_hash, expected_size):
    path = path.resolve(strict=True)
    if not path.is_file() or path.stat().st_size != expected_size:
        raise ValueError(f'Unexpected file size: {path}')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected_hash:
            raise ValueError(f'SHA-256 mismatch: {path}')
    return path


def download_projector(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(path.suffix + '.partial')
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > PROJECTOR_BYTES:
        raise ValueError('Partial projector is larger than expected; inspect it before retrying')
    if offset < PROJECTOR_BYTES:
        headers = {'Range': f'bytes={offset}-'} if offset else {}
        with urlopen(Request(PROJECTOR_URL, headers=headers), timeout=120) as response:
            if offset:
                expected = f'bytes {offset}-{PROJECTOR_BYTES - 1}/{PROJECTOR_BYTES}'
                if response.status != 206 or response.headers.get('Content-Range') != expected:
                    raise RuntimeError('Server did not honor the requested resume range')
            with partial.open('ab' if offset else 'wb') as stream:
                while chunk := response.read(4 * 1024 * 1024):
                    stream.write(chunk)
    verified_file(partial, PROJECTOR_SHA256, PROJECTOR_BYTES)
    partial.replace(path)
    return path


class LocalOllama:
    def __init__(self, endpoint):
        endpoint = endpoint.rstrip('/')
        parsed = urlsplit(endpoint)
        if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
            raise ValueError('Use an HTTP Ollama endpoint bound to the local machine')
        if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
            raise ValueError('Endpoint must be a plain local service origin')
        self.endpoint = endpoint
        self.host = parsed.hostname
        self.port = parsed.port or 80

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=600)
        encoded = json.dumps(body).encode('utf-8') if body is not None else None
        try:
            connection.request(method, path, encoded, {'Content-Type': 'application/json'})
            response = connection.getresponse()
            raw = response.read()
            if response.status >= 400:
                raise RuntimeError(f'Ollama {method} {path}: {response.status}: {raw[:2000]!r}')
            return json.loads(raw) if raw else None
        finally:
            connection.close()

    def upload_if_missing(self, path, digest):
        route = f'/api/blobs/sha256:{digest}'
        connection = http.client.HTTPConnection(self.host, self.port, timeout=600)
        try:
            connection.request('HEAD', route)
            response = connection.getresponse()
            response.read()
            status = response.status
        finally:
            connection.close()
        if status == 200:
            return
        if status != 404:
            raise RuntimeError(f'Ollama blob HEAD failed: {status}')
        connection = http.client.HTTPConnection(self.host, self.port, timeout=600)
        try:
            connection.putrequest('POST', route)
            connection.putheader('Content-Type', 'application/octet-stream')
            connection.putheader('Content-Length', str(path.stat().st_size))
            connection.endheaders()
            with path.open('rb') as stream:
                while chunk := stream.read(4 * 1024 * 1024):
                    connection.send(chunk)
            response = connection.getresponse()
            raw = response.read()
            if response.status not in (200, 201):
                raise RuntimeError(f'Ollama blob upload failed: {response.status}: {raw[:2000]!r}')
        finally:
            connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language-gguf', type=Path, required=True)
    parser.add_argument('--projector', type=Path, required=True)
    parser.add_argument('--download-projector', action='store_true')
    parser.add_argument('--endpoint', default='http://127.0.0.1:11435')
    parser.add_argument('--model', default='make3d:9b-vision')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--gpu-layers', type=int, default=0,
                        help='Language GPU layers; default 0 uses the verified CPU sketch path')
    parser.add_argument('--batch-size', type=int, default=32)
    args = parser.parse_args()
    if not -1 <= args.gpu_layers <= 256 or not 1 <= args.batch_size <= 1024:
        parser.error('Invalid GPU layer or batch budget')
    client = LocalOllama(args.endpoint)
    language = verified_file(args.language_gguf, LANGUAGE_SHA256, LANGUAGE_BYTES)
    if not args.projector.exists():
        if not args.download_projector:
            parser.error('Projector is missing; supply its path or use --download-projector')
        download_projector(args.projector)
    projector = verified_file(args.projector, PROJECTOR_SHA256, PROJECTOR_BYTES)
    client.upload_if_missing(language, LANGUAGE_SHA256)
    client.upload_if_missing(projector, PROJECTOR_SHA256)
    result = client.request('POST', '/api/create', {
        'model': args.model,
        'files': {'model.gguf': f'sha256:{LANGUAGE_SHA256}', 'mmproj.gguf': f'sha256:{PROJECTOR_SHA256}'},
        'parameters': {'num_ctx': 4096, 'temperature': 0.15,
                       'num_gpu': args.gpu_layers, 'num_batch': args.batch_size},
        'stream': False,
    })
    shown = client.request('POST', '/api/show', {'model': args.model})
    if result.get('status') != 'success' or 'vision' not in shown.get('capabilities', []):
        raise RuntimeError('Ollama import did not report an inferred vision capability')
    report = {
        'created_at': datetime.now(timezone.utc).isoformat(),
        'endpoint': client.endpoint,
        'model': args.model,
        'base_model': 'xtools-at/DeepSeek-V4-Pro-Qwen3.5-9B-UNCENSORED-heretic',
        'language_sha256': LANGUAGE_SHA256,
        'language_weights_changed': False,
        'vision_projector': {'repo': PROJECTOR_REPO, 'revision': PROJECTOR_REVISION,
                             'filename': PROJECTOR_FILENAME, 'sha256': PROJECTOR_SHA256,
                             'bytes': PROJECTOR_BYTES, 'license': 'apache-2.0'},
        'capabilities': shown['capabilities'],
        'image_input_verified': False,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'vision-setup.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
