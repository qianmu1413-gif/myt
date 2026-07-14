import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_ROOT = PROJECT_ROOT / "selfbuilt-myt-image" / "scripts"
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from audit_myt_image_effective_layers import audit_image  # noqa: E402


def tar_bytes(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    archive.addfile(info, io.BytesIO(data))


class AuditMytImageEffectiveLayersTests(unittest.TestCase):
    def test_audit_uses_last_super_img_as_effective_layer(self):
        layer0 = tar_bytes({"super.img": b"base"})
        layer1 = tar_bytes({"system/bin/hidden.sh": b"hidden"})
        layer2 = tar_bytes({"super.img": b"patched"})

        manifest = [{"RepoTags": ["local/test:latest"], "Layers": ["layer0.tar", "layer1.tar", "layer2.tar"]}]

        with tempfile.TemporaryDirectory() as tmp:
            image_path = Path(tmp) / "image.tar"
            with tarfile.open(image_path, "w") as archive:
                add_bytes(archive, "manifest.json", json.dumps(manifest).encode())
                add_bytes(archive, "layer0.tar", layer0)
                add_bytes(archive, "layer1.tar", layer1)
                add_bytes(archive, "layer2.tar", layer2)

            result = audit_image(image_path, sample_limit=10)

        self.assertEqual(result["effective_super_layer_index"], 2)
        self.assertEqual(result["all_super_layer_indexes"], [0, 2])
        self.assertEqual(result["hidden_dynamic_overlay_after_super"], [])
        self.assertIn("最后生效的 super.img", result["conclusions"][0])


if __name__ == "__main__":
    unittest.main()
