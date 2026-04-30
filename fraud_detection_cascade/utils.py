import hashlib
import json
import mimetypes
import os
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Sequence
from urllib.parse import urlparse, urlunparse

import numpy as np
from PIL import Image, ImageEnhance, ImageOps
from dotenv import load_dotenv


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def set_global_seed(seed: int):
    random.seed(seed)
    np.random.seed(seed)


def sha1_text(value: str) -> str:
    return hashlib.sha1(value.encode("utf-8")).hexdigest()


def sha1_bytes(value: bytes) -> str:
    return hashlib.sha1(value).hexdigest()


def save_json(payload, path: Path):
    ensure_dir(path.parent)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")


def load_json(path: Path, default=None):
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text(encoding="utf-8"))


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_module_env(module_root: Path):
    env_path = module_root / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=False)


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def normalize_whitespace(value: str) -> str:
    return " ".join(str(value or "").split())


def normalize_url(value: str, keep_query: bool = True) -> str:
    value = normalize_whitespace(value)
    if not value:
        return ""
    parsed = urlparse(value)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path or ""
    if path.endswith("/") and path != "/":
        path = path.rstrip("/")
    query = parsed.query if keep_query else ""
    return urlunparse((scheme, netloc, path, "", query, ""))


def safe_slug(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in normalize_whitespace(value))
    while "--" in cleaned:
        cleaned = cleaned.replace("--", "-")
    return cleaned.strip("-") or "item"


def copy_image(src: Path, dst: Path):
    ensure_dir(dst.parent)
    shutil.copy2(src, dst)


def image_extensions() -> Sequence[str]:
    return [".jpg", ".jpeg", ".png", ".webp"]


def load_image_rgb(path: Path) -> Image.Image:
    with Image.open(path) as image:
        return image.convert("RGB")


def save_jpeg_with_noise(image: Image.Image, output_path: Path, rng: random.Random, quality_min=70, quality_max=90):
    image = image.convert("RGB")

    brightness_scale = rng.uniform(1.0 - 0.18, 1.0 + 0.18)
    contrast_scale = rng.uniform(1.0 - 0.18, 1.0 + 0.18)
    image = ImageEnhance.Brightness(image).enhance(brightness_scale)
    image = ImageEnhance.Contrast(image).enhance(contrast_scale)

    crop_fraction = rng.uniform(0.88, 1.0)
    if crop_fraction < 0.999:
        new_w = max(32, int(image.width * crop_fraction))
        new_h = max(32, int(image.height * crop_fraction))
        left = rng.randint(0, max(0, image.width - new_w))
        top = rng.randint(0, max(0, image.height - new_h))
        image = image.crop((left, top, left + new_w, top + new_h))
        image = ImageOps.fit(image, (max(256, new_w), max(256, new_h)))

    ensure_dir(output_path.parent)
    quality = rng.randint(quality_min, quality_max)
    image.save(output_path, format="JPEG", quality=quality, optimize=True)


def guess_extension(source_url: str = "", content_type: str = "") -> str:
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type:
        guessed = mimetypes.guess_extension(content_type)
        if guessed:
            if guessed == ".jpe":
                return ".jpg"
            return guessed
    suffix = Path(urlparse(source_url).path).suffix.lower()
    if suffix in image_extensions():
        return suffix
    return ".jpg"


def file_sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_existing_paths(paths: Sequence[Path]) -> list[Path]:
    return [path for path in paths if path.exists()]


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.width, image.height


def compute_image_phash(path: Path) -> str:
    try:
        import imagehash
    except Exception as exc:
        raise RuntimeError(
            "Perceptual hashing requires ImageHash. Install fraud_detection_cascade/requirements.txt first."
        ) from exc

    with Image.open(path) as image:
        return str(imagehash.phash(image.convert("RGB")))


def json_dumps_compact(payload) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def stratified_split_indices(labels: Sequence[int], train_ratio: float, val_ratio: float, seed: int):
    labels = np.asarray(labels)
    indices = np.arange(len(labels))
    rng = np.random.default_rng(seed)

    train_indices = []
    val_indices = []
    test_indices = []

    for label in np.unique(labels):
        label_indices = indices[labels == label]
        rng.shuffle(label_indices)

        n_total = len(label_indices)
        n_train = int(round(n_total * train_ratio))
        n_val = int(round(n_total * val_ratio))
        n_train = min(n_train, n_total)
        n_val = min(n_val, max(0, n_total - n_train))

        train_indices.extend(label_indices[:n_train])
        val_indices.extend(label_indices[n_train : n_train + n_val])
        test_indices.extend(label_indices[n_train + n_val :])

    return np.array(train_indices), np.array(val_indices), np.array(test_indices)


def chunked(values: Sequence, size: int) -> Iterable[Sequence]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


def has_image_extension(path: Path) -> bool:
    return path.suffix.lower() in image_extensions()


def list_images(root: Path) -> list[Path]:
    if not root.exists():
        return []
    return sorted(path for path in root.rglob("*") if path.is_file() and has_image_extension(path))
