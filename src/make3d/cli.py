"""Build local 3D scenes and sketch-based CAD assemblies with Ollama."""

import argparse
import json
from pathlib import Path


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
    sketch = sub.add_parser("sketch", help="Build a concept CAD assembly from a reference sketch using Ollama vision")
    sketch.add_argument("image", type=Path)
    sketch.add_argument("prompt", nargs="?", default="Build a concept model from this sketch. State any inferred dimensions and hidden features.")
    sketch.add_argument("--out", type=Path, required=True)
    sketch.add_argument("--model", default="make3d:9b-vision")
    sketch.add_argument("--endpoint")
    sketch.add_argument("--seed", type=int, default=0)
    sketch.add_argument("--workflow", choices=["auto", "engine", "cad", "axial", "profile"], default="auto")
    sub.add_parser("skills",help="List the actual local engine skill pack")
    recognize=sub.add_parser("engine-recognize",help="Recognize an engine component/evidence graph using local vision skills")
    recognize.add_argument("image",type=Path)
    recognize.add_argument("prompt",nargs="?",default="Identify visible engine structure; distinguish unknown and inferred parts.")
    recognize.add_argument("--out",type=Path,required=True)
    recognize.add_argument("--model",default="make3d:9b-vision")
    recognize.add_argument("--endpoint")
    studio = sub.add_parser("studio", help="Open the local sketch upload and CAD preview server")
    studio.add_argument("--out", type=Path, required=True)
    studio.add_argument("--port", type=int, default=8768)
    studio.add_argument("--model", default="make3d:9b-vision")
    studio.add_argument("--endpoint")
    cad = sub.add_parser("cad", help="Export a validated editable CAD JSON specification")
    cad.add_argument("spec", type=Path)
    cad.add_argument("--out", type=Path, required=True)
    axial = sub.add_parser("axial", help="Expand an explicit axial-machine recipe into CAD")
    axial.add_argument("recipe", type=Path)
    axial.add_argument("--out", type=Path, required=True)
    concept = sub.add_parser("concept", help="Rebuild a semantic axial-machine concept recipe")
    concept.add_argument("recipe", type=Path)
    concept.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "skills":
        from .skillpack import list_engine_skills
        print(json.dumps(list_engine_skills(),ensure_ascii=False))
    elif args.command == "engine-recognize":
        from .engine_structure import analyze_engine_structure,save_structure_analysis
        result=analyze_engine_structure(args.image,args.prompt,model=args.model,endpoint=args.endpoint,progress=lambda msg:print(msg,flush=True))
        saved=save_structure_analysis(result,args.out,image_path=args.image)
        print(json.dumps(saved,ensure_ascii=False))
    elif args.command == "generate":
        from .ollama import generate_scene
        from .scene import export_scene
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
    elif args.command == "sketch":
        from .sketch import build_sketch
        print(json.dumps(build_sketch(args.image, args.prompt, args.out,
                         model=args.model, endpoint=args.endpoint, seed=args.seed,
                         workflow=args.workflow), ensure_ascii=False))
    elif args.command == "studio":
        from .studio import serve_studio
        serve_studio(args.out, args.port, endpoint=args.endpoint, model=args.model)
    elif args.command == "cad":
        from .cad import export_cad
        print(json.dumps(export_cad(json.loads(args.spec.read_text(encoding="utf-8")), args.out), ensure_ascii=False))
    elif args.command == "axial":
        from .mechanical import export_axial_recipe
        print(json.dumps(export_axial_recipe(json.loads(args.recipe.read_text(encoding="utf-8")), args.out), ensure_ascii=False))
    elif args.command == "concept":
        from .concept import export_concept_recipe
        print(json.dumps(export_concept_recipe(json.loads(args.recipe.read_text(encoding="utf-8")), args.out), ensure_ascii=False))


if __name__ == "__main__":
    main()
