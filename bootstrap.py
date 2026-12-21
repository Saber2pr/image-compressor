"""Run the encoder in its own Python environment without replacing caller packages."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv


def main():
    action = Path(__file__).resolve().parent
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    root = (workspace / os.environ.get("COMPRESSOR_PATH", ".")).resolve()
    if not root.is_relative_to(workspace) or not root.is_dir():
        raise ValueError("path must be an existing directory inside GITHUB_WORKSPACE")
    stage = os.environ.get("COMPRESSOR_STAGE", "false").strip().lower()
    if stage not in {"true", "false"}:
        raise ValueError("stage must be true or false")
    options = {
        "quality": int(os.environ.get("COMPRESSOR_QUALITY", "82")),
        "max-dimension": int(os.environ.get("COMPRESSOR_MAX_DIMENSION", "2048")),
        "method": int(os.environ.get("COMPRESSOR_METHOD", "6")),
    }
    if not 1 <= options["quality"] <= 100 or not 0 <= options["max-dimension"] <= 16383 or not 0 <= options["method"] <= 6:
        raise ValueError("quality must be 1-100, max-dimension 0-16383, method 0-6")
    environment = Path(tempfile.mkdtemp(prefix="image-compressor-", dir=os.environ["RUNNER_TEMP"]))
    try:
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(action / "requirements.txt")], check=True)
        command = [str(python), str(action / "scripts/generate_webp.py"), "--root", str(root)]
        for key, value in options.items():
            command.extend([f"--{key}", str(value)])
        command.extend(["--manifest", os.environ.get("COMPRESSOR_MANIFEST", ".image-compressor-manifest.json")])
        if stage == "true":
            command.append("--stage")
        subprocess.run(command, check=True)
    finally:
        shutil.rmtree(environment)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        message = str(error).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error::{message}", file=sys.stderr)
        sys.exit(1)
