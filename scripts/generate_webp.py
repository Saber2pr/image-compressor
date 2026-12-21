"""Generate compressed WebP siblings of tracked raster images; keep originals."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import warnings

from PIL import Image, ImageOps

EXTENSIONS = {".jpg", ".jpeg", ".png", ".apng", ".gif", ".bmp", ".tif", ".tiff", ".ico", ".avif"}
MANIFEST = ".image-compressor-manifest.json"
SETTINGS = {"version": 1, "quality": 82, "max_edge": 2048, "method": 6}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(data)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def encode(data, settings=SETTINGS):
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            animated = getattr(image, "is_animated", False)
            start = 1 if image.info.get("default_image") else 0
            count = image.n_frames - start if animated else 1
            width, height = image.size
            ratio = min(1, settings["max_edge"] / max(width, height)) if settings["max_edge"] else 1
            if count > 500 or count * int(width * ratio) * int(height * ratio) > 100_000_000:
                raise ValueError("Animation is too large to convert safely")
            profile = image.info.get("icc_profile")
            loop = image.info.get("loop", 1)
            frames, durations = [], []
            for index in range(start, start + count):
                image.seek(index)
                durations.append(image.info.get("duration", 100))
                frame = ImageOps.exif_transpose(image.copy()).convert("RGBA")
                if settings["max_edge"]:
                    frame.thumbnail((settings["max_edge"], settings["max_edge"]), Image.Resampling.LANCZOS)
                frames.append(frame)
            options = {"quality": settings["quality"], "method": settings["method"], "exact": True}
            if profile:
                options["icc_profile"] = profile
            if animated:
                options.update(save_all=True, append_images=frames[1:], duration=durations, loop=loop)
            output = io.BytesIO()
            frames[0].save(output, format="WEBP", **options)
            return output.getvalue()


def generate(root, stage=False, log=print, quality=82, max_dimension=2048, method=6, manifest_name=MANIFEST):
    if not 1 <= quality <= 100 or not 0 <= method <= 6 or not 0 <= max_dimension <= 16383:
        raise ValueError("quality must be 1-100, method 0-6, max-dimension 0-16383")
    relative_manifest = Path(manifest_name)
    if (relative_manifest.is_absolute() or ".." in relative_manifest.parts
            or relative_manifest.suffix != ".json" or relative_manifest.parts[0] == ".git"):
        raise ValueError("manifest must be a relative JSON path inside the selected directory")
    settings = {**SETTINGS, "quality": quality, "max_edge": max_dimension, "method": method}
    root = Path(root).resolve()
    if not (root / relative_manifest).resolve().is_relative_to(root):
        raise ValueError("manifest must stay inside the selected directory")
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    sources = sorted(name for name in tracked if Path(name).suffix.lower() in EXTENSIONS and (root / name).exists())
    manifest_path = root / relative_manifest
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {"version": 1, "images": {}}
    if manifest.get("version") != 1 or not isinstance(manifest.get("images"), dict):
        raise ValueError("Invalid WebP manifest")
    entries = manifest["images"]
    changed, source_bytes, output_bytes, converted = set(), 0, 0, 0

    def save_manifest():
        atomic_write(manifest_path, (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode())
        changed.add(relative_manifest.as_posix())

    for name in sources:
        source = root / name
        if source.is_symlink() or not source.resolve().is_relative_to(root):
            raise ValueError(f"Image must be a regular file inside the repository: {name}")
        target_name = name + ".webp"
        target = root / target_name
        if target.is_symlink():
            raise ValueError(f"Refusing to overwrite symlink: {target_name}")
        previous = entries.get(name)
        if target.exists() and previous is None:
            raise ValueError(f"Unmanaged WebP already exists; rename it before generating: {target_name}")
        original = source.read_bytes()
        fingerprint = {"source": digest(original), "settings": settings}
        if previous and all(previous.get(key) == value for key, value in fingerprint.items()) and target.exists() and previous.get("output") == digest(target.read_bytes()):
            data = target.read_bytes()
        else:
            data = encode(original, settings)
            atomic_write(target, data)
            entries[name] = {**fingerprint, "output": digest(data)}
            changed.add(target_name)
            save_manifest()
            converted += 1
        source_bytes += len(original)
        output_bytes += len(data)
        log(f"{json.dumps(name, ensure_ascii=False)} -> {json.dumps(target_name, ensure_ascii=False)}: {len(original):,} -> {len(data):,} bytes")

    for name in sorted(set(entries) - set(sources)):
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in EXTENSIONS:
            raise ValueError("Invalid source path in WebP manifest")
        target_name = name + ".webp"
        target = root / target_name
        if not target.resolve().is_relative_to(root) or target.is_symlink():
            raise ValueError("Invalid output path in WebP manifest")
        # Remove only unmodified outputs owned by this generator.
        if target.exists() and digest(target.read_bytes()) == entries[name].get("output"):
            target.unlink()
            changed.add(target_name)
        del entries[name]
        save_manifest()

    if stage and changed:
        subprocess.run(["git", "--literal-pathspecs", "add", "--pathspec-from-file=-", "--pathspec-file-nul"], cwd=root,
                       input=b"".join(name.encode() + b"\0" for name in sorted(changed)), check=True)
    saving = (1 - output_bytes / source_bytes) * 100 if source_bytes else 0
    summary = f"WebP: {len(sources)} images, {converted} converted; {source_bytes:,} -> {output_bytes:,} bytes ({saving:.1f}% smaller)."
    log(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as handle:
            handle.write(f"### Compressed WebP images\n\n{summary}\n")
    results = {"images": len(sources), "converted": converted, "source-bytes": source_bytes,
               "output-bytes": output_bytes, "saved-percent": round(saving, 1), "changed": bool(changed)}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
            for key, value in results.items():
                handle.write(f"{key}={str(value).lower() if isinstance(value, bool) else value}\n")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--stage", action="store_true", help="Stage only generated outputs and their manifest")
    parser.add_argument("--quality", type=int, default=82)
    parser.add_argument("--max-dimension", type=int, default=2048)
    parser.add_argument("--method", type=int, default=6)
    parser.add_argument("--manifest", default=MANIFEST)
    arguments = parser.parse_args()
    generate(arguments.root, arguments.stage, quality=arguments.quality,
             max_dimension=arguments.max_dimension, method=arguments.method, manifest_name=arguments.manifest)
