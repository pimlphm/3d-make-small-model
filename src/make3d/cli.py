"""Generate a local GLB or serve and record the editable scene API."""

import argparse
import json
from pathlib import Path

from .ollama import generate_scene
from .scene import export_scene


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("generate")
    generate.add_argument("prompt")
    generate.add_argument("--out", type=Path, required=True)
    generate.add_argument("--model", default="make3d:9b-q4")
    generate.add_argument("--endpoint")
    generate.add_argument("--seed", type=int, default=0)
    server = sub.add_parser("serve")
    server.add_argument("--out", type=Path, required=True)
    server.add_argument("--port", type=int, default=8766)
    record = sub.add_parser("record")
    record.add_argument("--out", type=Path, required=True)
    record.add_argument("--endpoint", default="http://127.0.0.1:8766")
    collect = sub.add_parser("collect")
    collect.add_argument("--tasks", type=Path, required=True)
    collect.add_argument("--out", type=Path, required=True)
    collect.add_argument("--model", default="make3d:9b-q4")
    collect.add_argument("--endpoint")
    collect.add_argument("--variants", type=int, default=2)
    practice_parser = sub.add_parser("practice")
    practice_parser.add_argument("prompt")
    practice_parser.add_argument("--out", type=Path, required=True)
    practice_parser.add_argument("--model", default="make3d:9b-q4")
    practice_parser.add_argument("--endpoint")
    practice_parser.add_argument("--rea-endpoint", default="http://127.0.0.1:8767")
    args = parser.parse_args()
    if args.command == "generate":
        scene, metrics = generate_scene(args.prompt, endpoint=args.endpoint, model=args.model, seed=args.seed)
        result = export_scene(scene, args.out)
        print(json.dumps({"files": result, "metrics": metrics}, ensure_ascii=False))
    elif args.command == "serve":
        from .server import serve
        serve(args.out, args.port)
    elif args.command == "record":
        from .recording import record_session
        print(record_session(args.endpoint, args.out))
    elif args.command == "collect":
        from .distill import collect
        collect(args.tasks, args.out, args.model, args.endpoint, args.variants)
    elif args.command == "practice":
        from .rea import practice
        print(json.dumps(practice(args.prompt, args.out, args.model, args.endpoint, args.rea_endpoint)))


if __name__ == "__main__":
    main()
