"""Upload a prepared model directory using the user's Hugging Face login."""

import argparse
from pathlib import Path
import os


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_id", help="Your Hugging Face username/repository")
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--home", type=Path, required=True)
    args = parser.parse_args()
    home = args.home.resolve()
    home.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(home)
    from huggingface_hub import HfApi, get_token
    token = get_token()
    if not token:
        raise SystemExit("Log in with hf auth login using the same HF_HOME, then rerun.")
    api = HfApi(token=token)
    api.whoami()
    folder = args.folder.resolve()
    if not (folder / "README.md").is_file() or not list(folder.glob("*.gguf")):
        raise SystemExit("A model card and GGUF are required in the upload folder.")
    api.create_repo(args.repo_id, repo_type="model", private=False, exist_ok=True)
    commit = api.upload_folder(
        repo_id=args.repo_id, repo_type="model", folder_path=str(folder),
        allow_patterns=["README.md", "LICENSE", "NOTICE", "Modelfile", "*.json", "*.gguf"],
        commit_message="Publish 3D Make 9B local tool integration",
    )
    print(commit.commit_url)


if __name__ == "__main__":
    main()
