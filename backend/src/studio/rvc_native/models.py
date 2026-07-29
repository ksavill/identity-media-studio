"""Checksum-pinned model manifest and installer for the native RVC runtime."""

from __future__ import annotations

import argparse
import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from studio.rvc_native.paths import model_root

BASE_URL = "https://huggingface.co/IAHispano/Applio/resolve/main/Resources"


@dataclass(frozen=True)
class ModelFile:
    key: str
    relative_path: str
    sha256: str
    size_class: str

    @property
    def url(self) -> str:
        return f"{BASE_URL}/{self.relative_path}"


MODEL_FILES = (
    ModelFile(
        "contentvec_config",
        "embedders/contentvec/config.json",
        "2ddde063b795d38d9051a7215a092fecf4cfe148b54251e38de51d88d356898b",
        "inference",
    ),
    ModelFile(
        "contentvec",
        "embedders/contentvec/pytorch_model.bin",
        "d8dd400e054ddf4e6be75dab5a2549db748cc99e756a097c496c099f65a4854e",
        "inference",
    ),
    ModelFile(
        "rmvpe",
        "predictors/rmvpe.pt",
        "6d62215f4306e3ca278246188607209f09af3dc77ed4232efdd069798c4ec193",
        "inference",
    ),
    ModelFile(
        "hifigan_d_32k",
        "pretrained_v2/f0D32k.pth",
        "bd7134e7793674c85474d5145d2d982e3c5d8124fc7bb6c20f710ed65808fa8a",
        "training",
    ),
    ModelFile(
        "hifigan_d_40k",
        "pretrained_v2/f0D40k.pth",
        "6b6ab091e70801b28e3f41f335f2fc5f3f35c75b39ae2628d419644ec2b0fa09",
        "training",
    ),
    ModelFile(
        "hifigan_d_48k",
        "pretrained_v2/f0D48k.pth",
        "2269b73c7a4cf34da09aea99274dabf99b2ddb8a42cbfb065fb3c0aa9a2fc748",
        "training",
    ),
    ModelFile(
        "hifigan_g_32k",
        "pretrained_v2/f0G32k.pth",
        "2332611297b8d88c7436de8f17ef5f07a2119353e962cd93cda5806d59a1133d",
        "training",
    ),
    ModelFile(
        "hifigan_g_40k",
        "pretrained_v2/f0G40k.pth",
        "3b2c44035e782c4b14ddc0bede9e2f4a724d025cd073f736d4f43708453adfcb",
        "training",
    ),
    ModelFile(
        "hifigan_g_48k",
        "pretrained_v2/f0G48k.pth",
        "b5d51f589cc3632d4eae36a315b4179397695042edc01d15312e1bddc2b764a4",
        "training",
    ),
    ModelFile(
        "refinegan_d_24k",
        "refinegan/f0D24k.pth",
        "a2207181b3fe6d91bb54355ab9822905e64f3e40f3793045f770bfb407a1d5f3",
        "training",
    ),
    ModelFile(
        "refinegan_d_32k",
        "refinegan/f0D32k.pth",
        "3156102c0578a5c4a426a00e454abff274f287f4146c9db757546d36544296f7",
        "training",
    ),
    ModelFile(
        "refinegan_g_24k",
        "refinegan/f0G24k.pth",
        "182901b02c47fd065a885d7f0b4b1256d8667373d687434e840a557fb4d3d5e3",
        "training",
    ),
    ModelFile(
        "refinegan_g_32k",
        "refinegan/f0G32k.pth",
        "daad0a22ade3a1f206a65432ffe1705d090631b856d46781a8703e4ce0203484",
        "training",
    ),
)

BY_KEY = {item.key: item for item in MODEL_FILES}


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def destination(item: ModelFile, root: Path | None = None) -> Path:
    relative = item.relative_path.replace("embedders/contentvec", "contentvec")
    relative = relative.replace("pretrained_v2/", "pretrained/hifi-gan/")
    relative = relative.replace("refinegan/", "pretrained/refinegan/")
    return (root or model_root()) / relative


def ready(item: ModelFile, root: Path | None = None) -> bool:
    path = destination(item, root)
    return path.is_file() and _digest(path) == item.sha256


def install(item: ModelFile, root: Path | None = None) -> Path:
    target = destination(item, root)
    target.parent.mkdir(parents=True, exist_ok=True)
    if ready(item, root):
        return target
    lock = target.with_suffix(target.suffix + ".lock")
    deadline = time.monotonic() + 900
    while True:
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(descriptor)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out waiting for model download {item.key}") from None
            time.sleep(1)
            if ready(item, root):
                return target
    partial = target.with_suffix(target.suffix + ".partial")
    try:
        url = item.url
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.netloc != "huggingface.co"
            or not parsed.path.startswith("/IAHispano/Applio/resolve/main/Resources/")
        ):
            raise ValueError("native RVC models must use the approved HTTPS repository")
        request = Request(url, headers={"User-Agent": "Studio-V4-native-RVC/1"})
        digest = hashlib.sha256()
        # The URL is constructed from a fixed manifest and validated immediately above.
        with urlopen(request, timeout=300) as response, partial.open("wb") as output:  # nosec B310
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != item.sha256:
            raise RuntimeError(f"checksum mismatch for native RVC model {item.key}")
        partial.replace(target)
        return target
    finally:
        partial.unlink(missing_ok=True)
        lock.unlink(missing_ok=True)


def ensure(*, training: bool = False, root: Path | None = None) -> dict[str, Path]:
    product_training = {"hifigan_g_40k", "hifigan_d_40k"}
    selected = [
        item
        for item in MODEL_FILES
        if item.size_class == "inference" or (training and item.key in product_training)
    ]
    return {item.key: install(item, root) for item in selected}


def status(root: Path | None = None) -> dict[str, bool]:
    return {item.key: ready(item, root) for item in MODEL_FILES}


def main() -> None:
    parser = argparse.ArgumentParser(description="Install checksum-pinned Studio RVC models")
    parser.add_argument("--training", action="store_true", help="include pretrained trainers")
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    for key, path in ensure(training=args.training, root=args.root).items():
        print(f"{key}: {path}")


if __name__ == "__main__":
    main()
