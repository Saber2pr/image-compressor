import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

spec = importlib.util.spec_from_file_location("generate_webp", Path(__file__).parents[1] / "scripts/generate_webp.py")
webp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(webp)


class WebPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root).decode()

    def image(self, name, size=(80, 60), mode="RGB", color="red"):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.new(mode, size, color).save(target)
        self.git("add", "--", name)
        return target

    def generate(self, **kwargs):
        return webp.generate(self.root, log=lambda _: None, **kwargs)

    def test_nested_unicode_spaces_and_same_stem_are_independent(self):
        first = self.image("目录 a/cover.jpg")
        second = self.image("目录 a/cover.png", color="blue")
        before = [first.read_bytes(), second.read_bytes()]
        self.assertEqual(self.generate()["images"], 2)
        for source in [first, second]:
            with Image.open(str(source) + ".webp") as output:
                self.assertEqual(output.format, "WEBP")
                self.assertEqual(output.size, (80, 60))
        self.assertEqual(before, [first.read_bytes(), second.read_bytes()])

    def test_transparency_is_preserved(self):
        source = self.image("alpha.png", mode="RGBA", color=(0, 0, 0, 0))
        self.generate()
        with Image.open(str(source) + ".webp") as output:
            self.assertEqual(output.getpixel((0, 0))[3], 0)

    def test_large_images_shrink_and_small_images_do_not_grow(self):
        large = self.image("large.jpg", (3000, 1500))
        small = self.image("small.png", (30, 20))
        self.generate()
        for source, size in [(large, (2048, 1024)), (small, (30, 20))]:
            with Image.open(str(source) + ".webp") as output:
                self.assertEqual(output.size, size)

    def test_jpeg_exif_orientation_is_applied(self):
        source = self.root / "rotated.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (80, 40), "red").save(source, exif=exif)
        self.git("add", ".")
        self.generate()
        with Image.open(str(source) + ".webp") as output:
            self.assertEqual(output.size, (40, 80))
            self.assertNotIn(274, output.getexif())

    def test_animated_gif_keeps_frames_timing_and_loop(self):
        source = self.root / "animated.gif"
        Image.new("RGB", (20, 20), "red").save(source, save_all=True,
            append_images=[Image.new("RGB", (20, 20), "blue")], duration=[100, 200], loop=2)
        self.git("add", ".")
        self.generate()
        with Image.open(str(source) + ".webp") as output:
            self.assertEqual(output.n_frames, 2)
            self.assertEqual(output.info["loop"], 2)
            durations = []
            for index in range(2):
                output.seek(index)
                output.load()
                durations.append(output.info["duration"])
            self.assertEqual(durations, [100, 200])

    def test_ico_generates_webp_and_existing_webp_stays_unchanged(self):
        source = self.image("icon.ico", (64, 64))
        original = self.image("existing.webp")
        before = original.read_bytes()
        self.assertEqual(self.generate()["images"], 1)
        self.assertTrue(Path(str(source) + ".webp").exists())
        self.assertEqual(original.read_bytes(), before)

    def test_unchanged_run_is_noop_and_changed_source_is_regenerated(self):
        source = self.image("photo.jpg")
        self.assertEqual(self.generate()["converted"], 1)
        target = Path(str(source) + ".webp")
        before = target.read_bytes()
        timestamp = target.stat().st_mtime_ns
        manifest = (self.root / webp.MANIFEST).read_bytes()
        self.assertEqual(self.generate()["converted"], 0)
        self.assertEqual(target.stat().st_mtime_ns, timestamp)
        self.assertEqual((self.root / webp.MANIFEST).read_bytes(), manifest)
        Image.new("RGB", (80, 60), "blue").save(source)
        self.assertEqual(self.generate()["converted"], 1)
        self.assertNotEqual(target.read_bytes(), before)

    def test_missing_or_modified_generated_file_is_repaired(self):
        source = self.image("photo.png")
        self.generate()
        target = Path(str(source) + ".webp")
        target.unlink()
        self.assertEqual(self.generate()["converted"], 1)
        target.write_bytes(b"modified")
        self.assertEqual(self.generate()["converted"], 1)

    def test_unmanaged_output_is_not_overwritten(self):
        source = self.image("photo.jpg")
        target = Path(str(source) + ".webp")
        target.write_bytes(b"manual")
        with self.assertRaisesRegex(ValueError, "Unmanaged"):
            self.generate()
        self.assertEqual(target.read_bytes(), b"manual")

    def test_deleted_source_removes_only_owned_unchanged_output(self):
        source = self.image("photo.jpg")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture")
        self.generate()
        self.git("rm", "--", "photo.jpg")
        self.generate()
        self.assertFalse(Path(str(source) + ".webp").exists())
        self.assertEqual(json.loads((self.root / webp.MANIFEST).read_text())["images"], {})

    def test_modified_output_is_not_deleted_when_source_removed(self):
        source = self.image("photo.jpg")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture")
        self.generate()
        target = Path(str(source) + ".webp")
        target.write_bytes(b"manual")
        self.git("rm", "--", "photo.jpg")
        self.generate()
        self.assertEqual(target.read_bytes(), b"manual")

    def test_untracked_images_are_ignored_and_only_outputs_are_staged(self):
        self.image("photo.png")
        Image.new("RGB", (20, 20)).save(self.root / "untracked.png")
        # Commit fixture sources to distinguish generated files from originals.
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "fixture")
        self.generate(stage=True)
        self.assertEqual(set(self.git("diff", "--cached", "--name-only").splitlines()), {"photo.png.webp", webp.MANIFEST})
        self.assertFalse((self.root / "untracked.png.webp").exists())

    def test_invalid_image_fails_without_pretending_success(self):
        (self.root / "broken.jpg").write_bytes(b"invalid image")
        self.git("add", ".")
        with self.assertRaises(OSError):
            self.generate()

    def test_source_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as outside:
            image = Path(outside) / "outside.png"
            Image.new("RGB", (20, 20)).save(image)
            (self.root / "linked.png").symlink_to(image)
            self.git("add", ".")
            with self.assertRaisesRegex(ValueError, "regular file"):
                self.generate()

    def test_custom_quality_dimensions_and_settings_changes_regenerate(self):
        source = self.image("large.png", (2400, 1200))
        self.generate(max_dimension=0, quality=90)
        with Image.open(str(source) + ".webp") as image:
            self.assertEqual(image.size, (2400, 1200))
        self.assertEqual(self.generate(max_dimension=0, quality=90)["converted"], 0)
        self.assertEqual(self.generate(max_dimension=800, quality=75)["converted"], 1)
        with Image.open(str(source) + ".webp") as image:
            self.assertEqual(image.size, (800, 400))

    def test_invalid_settings_and_manifest_paths_fail_before_writing(self):
        self.image("image.png")
        for arguments in [{"quality": 0}, {"quality": 101}, {"method": 7}, {"max_dimension": -1},
                          {"manifest_name": "../outside.json"}, {"manifest_name": ".git/cache.json"},
                          {"manifest_name": "/tmp/outside.json"}]:
            with self.assertRaises(ValueError):
                self.generate(**arguments)
        self.assertFalse((self.root / "image.png.webp").exists())

    def test_scoped_directory_leaves_other_images_alone(self):
        self.image("inside/image.png")
        self.image("outside.jpg")
        result = webp.generate(self.root / "inside", log=lambda _: None)
        self.assertEqual(result["images"], 1)
        self.assertTrue((self.root / "inside/image.png.webp").exists())
        self.assertFalse((self.root / "outside.jpg.webp").exists())

    def test_custom_manifest_and_action_outputs(self):
        self.image("image.png")
        output = self.root / "outputs.txt"
        with patch.dict(webp.os.environ, {"GITHUB_OUTPUT": str(output)}):
            self.assertTrue(self.generate(manifest_name=".github/images.json")["changed"])
            self.assertFalse(self.generate(manifest_name=".github/images.json")["changed"])
        self.assertTrue((self.root / ".github/images.json").exists())
        values = dict(line.split("=", 1) for line in output.read_text().splitlines())
        self.assertEqual(values["changed"], "false")
        self.assertEqual(values["converted"], "0")
        self.assertEqual(values["images"], "1")


if __name__ == "__main__":
    unittest.main()
