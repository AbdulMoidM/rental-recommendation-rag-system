import argparse
import logging
import os
import random
import shutil
import time
from collections import defaultdict
from dataclasses import asdict, replace
from io import BytesIO
from pathlib import Path
from typing import Iterable

import pandas as pd
import requests
from PIL import Image

from .config import DatasetBuildConfig, MODULE_ROOT
from .prompt_library import NEGATIVE_PROMPT, REAL_ESTATE_SEARCH_QUERIES, SYNTHETIC_PROMPTS
from .utils import (
    compute_image_phash,
    ensure_dir,
    file_sha1,
    guess_extension,
    image_size,
    load_module_env,
    normalize_url,
    now_utc_iso,
    require_env,
    save_jpeg_with_noise,
    save_json,
    set_global_seed,
    sha1_text,
    stratified_split_indices,
)


LOGGER = logging.getLogger("fraud_detection_cascade.dataset_pipeline")
PEXELS_SEARCH_URL = "https://api.pexels.com/v1/search"
UNSPLASH_SEARCH_URL = "https://api.unsplash.com/search/photos"
SYNTHETIC_MODEL_IDS = {
    "sdxl": ["stabilityai/stable-diffusion-xl-base-1.0"],
    "sd15": ["runwayml/stable-diffusion-v1-5"],
    "flux": ["black-forest-labs/FLUX.1-schnell"],
}


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    for logger_name in ["urllib3", "httpx", "httpcore", "PIL"]:
        logging.getLogger(logger_name).setLevel(logging.INFO if verbose else logging.WARNING)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Build the curated fraud-detection dataset.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="Download/generate images and create the dataset manifest.")
    build.add_argument("--output-dir", type=Path, default=DatasetBuildConfig().output_dir)
    build.add_argument("--real-target", type=int, default=DatasetBuildConfig().real_target)
    build.add_argument("--synthetic-target", type=int, default=DatasetBuildConfig().synthetic_target)
    build.add_argument("--golden-set-size", type=int, default=DatasetBuildConfig().golden_set_size)
    build.add_argument("--validation-fraction", type=float, default=DatasetBuildConfig().validation_fraction)
    build.add_argument("--test-fraction", type=float, default=DatasetBuildConfig().test_fraction)
    build.add_argument("--random-seed", type=int, default=DatasetBuildConfig().random_seed)
    build.add_argument("--jpeg-quality-min", type=int, default=DatasetBuildConfig().jpeg_quality_min)
    build.add_argument("--jpeg-quality-max", type=int, default=DatasetBuildConfig().jpeg_quality_max)
    build.add_argument("--real-provider", dest="real_providers", action="append", default=None)
    build.add_argument("--synthetic-backend", dest="synthetic_backends", action="append", default=None)
    build.add_argument("--skip-real-download", action="store_true")
    build.add_argument("--skip-synthetic-generation", action="store_true")
    build.add_argument("--strict-targets", action="store_true")
    build.add_argument("--perceptual-hash-threshold", type=int, default=DatasetBuildConfig().perceptual_hash_threshold)
    build.add_argument("--verbose", action="store_true")

    return parser


def _requests_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "fraud-detection-cascade/1.0"})
    return session


def _download_image(session: requests.Session, url: str, destination: Path) -> bool:
    try:
        response = session.get(url, timeout=60)
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "")
        suffix = guess_extension(url, content_type)
        destination = destination.with_suffix(suffix)
        ensure_dir(destination.parent)
        image = Image.open(BytesIO(response.content)).convert("RGB")
        image.save(destination)
        return True
    except Exception as exc:
        LOGGER.warning("Failed to download %s: %s", url, exc)
        return False


def _is_black_image(path: Path) -> bool:
    try:
        with Image.open(path) as image:
            extrema = image.convert("RGB").getextrema()
    except Exception:
        return False
    return all(channel_min == 0 and channel_max == 0 for channel_min, channel_max in extrema)


def _balanced_target_counts(total: int, values: list[str]) -> dict[str, int]:
    if not values:
        return {}
    base = total // len(values)
    remainder = total % len(values)
    counts: dict[str, int] = {}
    for index, value in enumerate(values):
        counts[value] = base + (1 if index < remainder else 0)
    return counts


def _select_records_for_target_counts(records: list[dict], key_name: str, target_counts: dict[str, int]) -> tuple[list[dict], dict[str, int]]:
    grouped: defaultdict[str, list[dict]] = defaultdict(list)
    for record in records:
        key = str(record.get(key_name, ""))
        if key in target_counts:
            grouped[key].append(record)

    selected: list[dict] = []
    kept_counts: dict[str, int] = {}
    for key, target in target_counts.items():
        ordered = sorted(grouped.get(key, []), key=lambda row: (str(row.get("created_at", "")), str(row.get("image_id", ""))))
        kept = ordered[:target]
        selected.extend(kept)
        kept_counts[key] = len(kept)
    return selected, kept_counts


def _pexels_candidates(session: requests.Session, query: str, page: int, api_key: str) -> Iterable[dict]:
    response = session.get(
        PEXELS_SEARCH_URL,
        headers={"Authorization": api_key},
        params={"query": query, "page": page, "per_page": 40, "orientation": "landscape"},
        timeout=60,
    )
    response.raise_for_status()
    for photo in response.json().get("photos", []):
        src = photo.get("src", {})
        image_url = src.get("large2x") or src.get("large") or src.get("original")
        if not image_url:
            continue
        yield {
            "provider_id": str(photo.get("id")),
            "provider": "pexels",
            "origin_url": photo.get("url", ""),
            "image_url": image_url,
            "query_or_prompt": query,
        }


def _unsplash_candidates(session: requests.Session, query: str, page: int, access_key: str) -> Iterable[dict]:
    response = session.get(
        UNSPLASH_SEARCH_URL,
        params={"query": query, "page": page, "per_page": 30, "client_id": access_key, "orientation": "landscape"},
        timeout=60,
    )
    response.raise_for_status()
    for photo in response.json().get("results", []):
        urls = photo.get("urls", {})
        image_url = urls.get("regular") or urls.get("full")
        if not image_url:
            continue
        yield {
            "provider_id": str(photo.get("id")),
            "provider": "unsplash",
            "origin_url": photo.get("links", {}).get("html", ""),
            "image_url": image_url,
            "query_or_prompt": query,
        }


def _build_real_records(
    config: DatasetBuildConfig,
    strict_targets: bool = False,
    requested_counts: dict[str, int] | None = None,
) -> list[dict]:
    provider_names = [provider for provider in list(config.real_providers) if requested_counts is None or requested_counts.get(provider, 0) > 0]
    if not provider_names:
        return []

    output_root = ensure_dir(config.output_dir / "raw" / "real")
    session = _requests_session()
    seen_urls = set()
    records: list[dict] = []

    fetchers = {
        "pexels": lambda q, p: _pexels_candidates(session, q, p, require_env("PEXELS_API_KEY")),
        "unsplash": lambda q, p: _unsplash_candidates(session, q, p, require_env("UNSPLASH_ACCESS_KEY")),
    }

    for provider_index, provider_name in enumerate(provider_names):
        if provider_name not in fetchers:
            raise ValueError(f"Unsupported real provider: {provider_name}")

        if requested_counts is not None:
            provider_target = int(requested_counts.get(provider_name, 0))
        else:
            providers_left = len(provider_names) - provider_index
            remaining_total = max(0, config.real_target - len(records))
            provider_target = max(0, round(remaining_total / max(providers_left, 1)))
        provider_count = 0
        page = 1
        LOGGER.info("Collecting %s real images from %s", provider_target, provider_name)

        while provider_count < provider_target and page <= 20:
            query = REAL_ESTATE_SEARCH_QUERIES[(page - 1) % len(REAL_ESTATE_SEARCH_QUERIES)]
            try:
                candidates = list(fetchers[provider_name](query, page))
            except Exception as exc:
                LOGGER.warning("%s search failed on page %s: %s", provider_name, page, exc)
                break

            if not candidates:
                page += 1
                continue

            for candidate in candidates:
                normalized_url = normalize_url(candidate["image_url"])
                if not normalized_url or normalized_url in seen_urls:
                    continue

                item_id = f"{provider_name}_{candidate['provider_id']}_{sha1_text(normalized_url)[:12]}"
                destination = output_root / provider_name / item_id
                if not _download_image(session, normalized_url, destination):
                    continue

                raw_path = next((path for path in destination.parent.glob(f"{destination.name}.*") if path.is_file()), None)
                if raw_path is None:
                    continue
                width, height = image_size(raw_path)
                seen_urls.add(normalized_url)
                provider_count += 1
                records.append(
                    {
                        "image_id": item_id,
                        "label": "real",
                        "label_int": 0,
                        "source_type": "real",
                        "provider": provider_name,
                        "origin_url": candidate["origin_url"],
                        "image_url": normalized_url,
                        "query_or_prompt": candidate["query_or_prompt"],
                        "raw_path": str(raw_path.resolve()),
                        "processed_path": "",
                        "width": width,
                        "height": height,
                        "raw_sha1": file_sha1(raw_path),
                        "raw_phash": compute_image_phash(raw_path),
                        "created_at": now_utc_iso(),
                    }
                )
                if provider_count >= provider_target:
                    break
            page += 1

        LOGGER.info("Collected %s real images from %s", provider_count, provider_name)

    if strict_targets and len(records) < config.real_target:
        raise RuntimeError(f"Collected only {len(records)} real images out of target {config.real_target}")
    return records


class _SyntheticGenerator:
    def __init__(self, backend: str):
        self.backend = backend
        self.pipeline = None
        self.device = "cpu"

    def load(self):
        if self.pipeline is not None:
            return

        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        try:
            import torch
            from diffusers import DiffusionPipeline
        except Exception as exc:
            raise RuntimeError(
                "Synthetic image generation requires torch and diffusers. "
                "Install fraud_detection_cascade/requirements.txt first."
            ) from exc

        token = require_env("HF_TOKEN")
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            self.device = "mps"
            torch_dtype = torch.float32
        elif torch.cuda.is_available():
            self.device = "cuda"
            torch_dtype = torch.float16
        else:
            self.device = "cpu"
            torch_dtype = torch.float32

        model_ids = SYNTHETIC_MODEL_IDS[self.backend]
        last_exc: Exception | None = None
        for model_id in model_ids:
            try:
                self.pipeline = DiffusionPipeline.from_pretrained(
                    model_id,
                    token=token,
                    torch_dtype=torch_dtype,
                    use_safetensors=True,
                )
                LOGGER.info("Loaded synthetic backend %s from %s", self.backend, model_id)
                break
            except Exception as exc:
                LOGGER.warning("Failed loading %s from %s: %s", self.backend, model_id, exc)
                last_exc = exc
                self.pipeline = None
        if self.pipeline is None:
            raise RuntimeError(f"Unable to load any model for backend {self.backend}: {last_exc}")
        self.pipeline = self.pipeline.to(self.device)
        if hasattr(self.pipeline, "safety_checker") and self.backend != "flux":
            self.pipeline.safety_checker = None
            if hasattr(self.pipeline, "requires_safety_checker"):
                self.pipeline.requires_safety_checker = False
        if hasattr(self.pipeline, "enable_attention_slicing"):
            self.pipeline.enable_attention_slicing()
        if hasattr(self.pipeline, "enable_vae_slicing"):
            self.pipeline.enable_vae_slicing()
        if hasattr(self.pipeline, "set_progress_bar_config"):
            self.pipeline.set_progress_bar_config(disable=True)

    def generate(self, prompt: str, seed: int) -> Image.Image:
        self.load()

        import torch

        generator = None
        if self.device == "cpu":
            generator = torch.Generator(device="cpu").manual_seed(seed)
        elif self.device == "cuda":
            generator = torch.Generator(device="cuda").manual_seed(seed)
        elif self.device == "mps":
            generator = torch.Generator(device="cpu").manual_seed(seed)

        if self.backend == "flux":
            result = self.pipeline(
                prompt=prompt,
                guidance_scale=0.0,
                num_inference_steps=4,
                max_sequence_length=256,
                width=768,
                height=512,
                generator=generator,
            )
        else:
            result = self.pipeline(
                prompt=prompt,
                negative_prompt=NEGATIVE_PROMPT,
                guidance_scale=5.5,
                num_inference_steps=10,
                width=768,
                height=512,
                generator=generator,
            )
        return result.images[0].convert("RGB")


def _build_synthetic_records(
    config: DatasetBuildConfig,
    strict_targets: bool = False,
    requested_counts: dict[str, int] | None = None,
) -> list[dict]:
    backends = [backend for backend in list(config.synthetic_backends) if requested_counts is None or requested_counts.get(backend, 0) > 0]
    if not backends:
        return []

    generators = {backend: _SyntheticGenerator(backend) for backend in backends}
    output_root = ensure_dir(config.output_dir / "raw" / "synthetic")
    records: list[dict] = []
    available_backends = list(backends)
    generated_counts = {backend: 0 for backend in available_backends}
    target_counts = requested_counts or _balanced_target_counts(config.synthetic_target, available_backends)
    backend_offsets = {
        backend: sum(1 for _ in (output_root / backend).glob(f"{backend}_*"))
        for backend in available_backends
    }
    index = 0
    prompt_index = 0

    while available_backends and any(generated_counts[backend] < int(target_counts.get(backend, 0)) for backend in available_backends):
        backend = available_backends[index % len(available_backends)]
        if generated_counts[backend] >= int(target_counts.get(backend, 0)):
            available_backends = [candidate for candidate in available_backends if generated_counts[candidate] < int(target_counts.get(candidate, 0))]
            if not available_backends:
                break
            continue
        prompt = SYNTHETIC_PROMPTS[prompt_index % len(SYNTHETIC_PROMPTS)]
        backend_index = backend_offsets[backend] + generated_counts[backend]
        image_id = f"{backend}_{backend_index:04d}_{sha1_text(prompt)[:10]}"
        raw_path = output_root / backend / f"{image_id}.png"
        if raw_path.exists() and _is_black_image(raw_path):
            LOGGER.warning("Removing black synthetic image and regenerating: %s", raw_path)
            raw_path.unlink()
        if not raw_path.exists():
            LOGGER.info(
                "Generating synthetic image %s/%s via %s",
                len(records) + 1,
                sum(int(value) for value in target_counts.values()),
                backend,
            )
            try:
                image = generators[backend].generate(prompt, seed=config.random_seed + backend_index)
                ensure_dir(raw_path.parent)
                image.save(raw_path)
                if _is_black_image(raw_path):
                    raise RuntimeError(f"Synthetic backend {backend} produced a black image for prompt: {prompt}")
            except Exception as exc:
                LOGGER.warning("Synthetic backend %s failed and will be skipped: %s", backend, exc)
                available_backends = [candidate for candidate in available_backends if candidate != backend]
                if not available_backends:
                    break
                continue
        width, height = image_size(raw_path)
        records.append(
            {
                "image_id": image_id,
                "label": "synthetic",
                "label_int": 1,
                "source_type": "synthetic",
                "provider": backend,
                "origin_url": "",
                "image_url": "",
                "query_or_prompt": prompt,
                "raw_path": str(raw_path.resolve()),
                "processed_path": "",
                "width": width,
                "height": height,
                "raw_sha1": file_sha1(raw_path),
                "raw_phash": compute_image_phash(raw_path),
                "created_at": now_utc_iso(),
            }
        )
        generated_counts[backend] += 1
        index += 1
        prompt_index += 1

    target_total = sum(int(value) for value in target_counts.values())
    if strict_targets and len(records) < target_total:
        raise RuntimeError(f"Generated only {len(records)} synthetic images out of target {target_total}")
    if len(records) < target_total:
        LOGGER.warning(
            "Synthetic build completed short of target: %s/%s images. Available backends after failures: %s",
            len(records),
            target_total,
            ",".join(available_backends) or "none",
        )
    return records


def _augment_records(records: list[dict], config: DatasetBuildConfig) -> list[dict]:
    rng = random.Random(config.random_seed)
    processed_root = ensure_dir(config.output_dir / "processed")
    processed_records: list[dict] = []
    for record in records:
        processed_path = processed_root / record["label"] / f"{record['image_id']}.jpg"
        if not processed_path.exists():
            image = Image.open(record["raw_path"]).convert("RGB")
            save_jpeg_with_noise(
                image,
                processed_path,
                rng=rng,
                quality_min=config.jpeg_quality_min,
                quality_max=config.jpeg_quality_max,
            )
        width, height = image_size(processed_path)
        updated = dict(record)
        updated["processed_path"] = str(processed_path.resolve())
        updated["processed_sha1"] = file_sha1(processed_path)
        updated["processed_width"] = width
        updated["processed_height"] = height
        processed_records.append(updated)
    return processed_records


def _load_existing_raw_records(output_dir: Path) -> list[dict]:
    raw_records_path = output_dir / "raw_records.csv"
    if not raw_records_path.exists():
        return []
    frame = pd.read_csv(raw_records_path)
    records: list[dict] = []
    for record in frame.to_dict(orient="records"):
        raw_path = Path(str(record.get("raw_path", "")))
        if not raw_path.exists():
            continue
        if _is_black_image(raw_path):
            LOGGER.warning("Skipping cached raw record backed by black image: %s", raw_path)
            continue
        records.append(record)
    return records


def _hex_hamming_distance(left: str, right: str) -> int:
    if not left or not right or len(left) != len(right):
        return 999
    return sum(bin(int(a, 16) ^ int(b, 16)).count("1") for a, b in zip(left, right))


def _ensure_record_hashes(records: list[dict]) -> list[dict]:
    hydrated: list[dict] = []
    for record in records:
        updated = dict(record)
        raw_path = Path(str(updated.get("raw_path", "")))
        if raw_path.exists():
            if not str(updated.get("raw_sha1", "")).strip():
                updated["raw_sha1"] = file_sha1(raw_path)
            if not str(updated.get("raw_phash", "")).strip():
                updated["raw_phash"] = compute_image_phash(raw_path)
            if pd.isna(updated.get("width")) or pd.isna(updated.get("height")) or not updated.get("width") or not updated.get("height"):
                width, height = image_size(raw_path)
                updated["width"] = width
                updated["height"] = height
        hydrated.append(updated)
    return hydrated


def _assign_duplicate_groups(frame: pd.DataFrame, threshold: int) -> pd.DataFrame:
    if frame.empty:
        return frame

    parent = list(range(len(frame)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int):
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for _, label_frame in frame.groupby("label_int", dropna=False):
        label_indices = label_frame.index.tolist()
        sha_groups = defaultdict(list)
        for index in label_indices:
            raw_sha1 = str(frame.at[index, "raw_sha1"] or "").strip()
            if raw_sha1:
                sha_groups[raw_sha1].append(index)
        for group in sha_groups.values():
            head = group[0]
            for other in group[1:]:
                union(head, other)

        phash_indices = [index for index in label_indices if str(frame.at[index, "raw_phash"] or "").strip()]
        for offset, left in enumerate(phash_indices):
            left_hash = str(frame.at[left, "raw_phash"]).strip()
            for right in phash_indices[offset + 1 :]:
                right_hash = str(frame.at[right, "raw_phash"]).strip()
                if _hex_hamming_distance(left_hash, right_hash) <= threshold:
                    union(left, right)

    root_to_group: dict[int, str] = {}
    root_to_size: defaultdict[int, int] = defaultdict(int)
    roots = [find(index) for index in range(len(frame))]
    for root in roots:
        root_to_size[root] += 1
    next_group_id = 0
    group_ids = []
    group_sizes = []
    for row_number, root in enumerate(roots):
        if root not in root_to_group:
            label_int = int(frame.iloc[row_number]["label_int"])
            root_to_group[root] = f"group_{label_int}_{next_group_id:04d}"
            next_group_id += 1
        group_ids.append(root_to_group[root])
        group_sizes.append(root_to_size[root])

    result = frame.copy()
    result["dedupe_group_id"] = group_ids
    result["dedupe_group_size"] = group_sizes
    result["is_content_duplicate"] = result["dedupe_group_size"].astype(int) > 1
    return result


def _drop_content_duplicates(records: list[dict], config: DatasetBuildConfig) -> tuple[list[dict], pd.DataFrame]:
    frame = pd.DataFrame(_ensure_record_hashes(records))
    if frame.empty:
        return [], frame

    frame = _assign_duplicate_groups(frame, threshold=config.perceptual_hash_threshold)
    frame["resolution_score"] = pd.to_numeric(frame.get("width"), errors="coerce").fillna(0) * pd.to_numeric(
        frame.get("height"), errors="coerce"
    ).fillna(0)
    frame = frame.sort_values(
        by=["dedupe_group_size", "resolution_score", "image_id"],
        ascending=[False, False, True],
    ).reset_index(drop=True)
    deduped = frame.drop_duplicates(subset="dedupe_group_id", keep="first").copy()
    deduped["content_duplicate_rows_removed"] = deduped["dedupe_group_size"].astype(int) - 1
    duplicate_report = frame[
        [
            "image_id",
            "label",
            "provider",
            "raw_path",
            "raw_sha1",
            "raw_phash",
            "dedupe_group_id",
            "dedupe_group_size",
            "is_content_duplicate",
        ]
    ].copy()
    return deduped.to_dict(orient="records"), duplicate_report


def _assign_splits(records: list[dict], config: DatasetBuildConfig) -> pd.DataFrame:
    frame = pd.DataFrame(records)
    if frame.empty:
        return frame

    frame["split"] = "train"
    frame["is_golden_set"] = False
    if "dedupe_group_id" not in frame.columns:
        frame["dedupe_group_id"] = frame["image_id"].astype(str)

    group_frame = (
        frame.groupby("dedupe_group_id", as_index=False)
        .agg(label_int=("label_int", "first"), group_size=("image_id", "count"))
        .sort_values("dedupe_group_id")
        .reset_index(drop=True)
    )

    rng = random.Random(config.random_seed)
    golden_group_ids: set[str] = set()
    golden_count_per_label = config.golden_set_size // max(len(group_frame["label_int"].unique()), 1)
    for label_int in sorted(group_frame["label_int"].unique()):
        label_groups = group_frame[group_frame["label_int"] == label_int]["dedupe_group_id"].tolist()
        rng.shuffle(label_groups)
        selected_count = 0
        for group_id in label_groups:
            group_size = int(group_frame.loc[group_frame["dedupe_group_id"] == group_id, "group_size"].iloc[0])
            if selected_count >= golden_count_per_label:
                break
            golden_group_ids.add(group_id)
            selected_count += group_size

    if golden_group_ids:
        golden_mask = frame["dedupe_group_id"].isin(golden_group_ids)
        frame.loc[golden_mask, "split"] = "golden"
        frame.loc[golden_mask, "is_golden_set"] = True

    remaining_groups = group_frame[~group_frame["dedupe_group_id"].isin(golden_group_ids)].copy()
    if not remaining_groups.empty:
        train_ratio = max(0.0, 1.0 - config.validation_fraction - config.test_fraction)
        train_idx, val_idx, test_idx = stratified_split_indices(
            remaining_groups["label_int"].tolist(),
            train_ratio=train_ratio,
            val_ratio=config.validation_fraction,
            seed=config.random_seed,
        )
        ordered_groups = remaining_groups["dedupe_group_id"].to_numpy()
        group_to_split = {group_id: "train" for group_id in ordered_groups[train_idx]}
        group_to_split.update({group_id: "val" for group_id in ordered_groups[val_idx]})
        group_to_split.update({group_id: "test" for group_id in ordered_groups[test_idx]})
        frame["split"] = frame["dedupe_group_id"].map(group_to_split).fillna(frame["split"])

    return frame


def _write_review_templates(manifest: pd.DataFrame, output_dir: Path, seed: int):
    review_root = ensure_dir(output_dir / "review")
    public_root = ensure_dir(review_root / "public_review")
    internal_root = ensure_dir(review_root / "internal_review")
    image_root = ensure_dir(public_root / "images")
    golden = manifest[manifest["is_golden_set"]].copy()
    if golden.empty:
        return

    golden = golden.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    public_rows = []
    internal_rows = []
    for index, row in golden.iterrows():
        review_id = f"rev_{index + 1:04d}"
        source_path = Path(str(row["processed_path"]))
        destination = image_root / f"{review_id}{source_path.suffix.lower()}"
        shutil.copy2(source_path, destination)
        image_uri = f"file://{destination.resolve()}"
        public_rows.append(
            {
                "review_id": review_id,
                "image_uri": image_uri,
                "reviewer_label": "",
                "reviewer_confidence": "",
                "notes": "",
            }
        )
        internal_rows.append(
            {
                "review_id": review_id,
                "original_image_id": row["image_id"],
                "label": row["label"],
                "provider": row.get("provider", ""),
                "query_or_prompt": row.get("query_or_prompt", ""),
                "original_processed_path": str(source_path.resolve()),
                "blinded_local_path": str(destination.resolve()),
            }
        )

    pd.DataFrame(public_rows).to_csv(public_root / "golden_set_reviewer_a_blinded.csv", index=False)
    pd.DataFrame(public_rows).to_csv(public_root / "golden_set_reviewer_b_blinded.csv", index=False)
    pd.DataFrame(internal_rows).to_csv(internal_root / "review_id_mapping.csv", index=False)


def build_dataset(config: DatasetBuildConfig, *, skip_real_download: bool, skip_synthetic_generation: bool, strict_targets: bool):
    ensure_dir(config.output_dir)
    save_json(asdict(config), config.output_dir / "build_config.json")

    existing_records = _ensure_record_hashes(_load_existing_raw_records(config.output_dir))
    existing_real_records = [record for record in existing_records if int(record.get("label_int", 0)) == 0]
    existing_synthetic_records = [record for record in existing_records if int(record.get("label_int", 0)) == 1]

    real_target_counts = _balanced_target_counts(config.real_target, list(config.real_providers))
    synthetic_target_counts = _balanced_target_counts(config.synthetic_target, list(config.synthetic_backends))
    existing_real_records, kept_real_counts = _select_records_for_target_counts(existing_real_records, "provider", real_target_counts)
    existing_synthetic_records, kept_synthetic_counts = _select_records_for_target_counts(
        existing_synthetic_records,
        "provider",
        synthetic_target_counts,
    )

    real_records: list[dict] = list(existing_real_records if skip_real_download else [])
    synthetic_records: list[dict] = list(existing_synthetic_records if skip_synthetic_generation else [])

    if not skip_real_download:
        remaining_real_counts = {
            provider: max(0, int(real_target_counts.get(provider, 0)) - int(kept_real_counts.get(provider, 0)))
            for provider in config.real_providers
        }
        remaining_target = sum(remaining_real_counts.values())
        real_records = list(existing_real_records)
        if remaining_target > 0:
            real_records.extend(
                _build_real_records(
                    replace(config, real_target=remaining_target),
                    strict_targets=strict_targets,
                    requested_counts=remaining_real_counts,
                )
            )
    if not skip_synthetic_generation:
        remaining_synthetic_counts = {
            backend: max(0, int(synthetic_target_counts.get(backend, 0)) - int(kept_synthetic_counts.get(backend, 0)))
            for backend in config.synthetic_backends
        }
        remaining_target = sum(remaining_synthetic_counts.values())
        synthetic_records = list(existing_synthetic_records)
        if remaining_target > 0:
            synthetic_records.extend(
                _build_synthetic_records(
                    replace(config, synthetic_target=remaining_target),
                    strict_targets=strict_targets,
                    requested_counts=remaining_synthetic_counts,
                )
            )

    combined_records = real_records + synthetic_records
    if not combined_records:
        raise RuntimeError("No records were built. Check your provider settings and credentials.")

    combined_records = _ensure_record_hashes(combined_records)
    pd.DataFrame(combined_records).to_csv(config.output_dir / "raw_records.csv", index=False)

    deduped_records, duplicate_report = _drop_content_duplicates(combined_records, config)
    duplicate_report.to_csv(config.output_dir / "duplicate_report.csv", index=False)

    processed_records = _augment_records(deduped_records, config)
    manifest = _assign_splits(processed_records, config)
    manifest_path = config.output_dir / "manifest.csv"
    manifest.to_csv(manifest_path, index=False)
    _write_review_templates(manifest, config.output_dir, seed=config.random_seed)

    duplicate_group_count = int(duplicate_report["dedupe_group_id"].nunique()) if not duplicate_report.empty else 0
    duplicate_rows_removed = int(len(combined_records) - len(deduped_records))
    duplicate_rows_before_split = int(duplicate_report["is_content_duplicate"].sum()) if not duplicate_report.empty else 0

    summary = {
        "created_at": now_utc_iso(),
        "record_count": int(len(manifest)),
        "raw_record_count": int(len(combined_records)),
        "real_count": int((manifest["label_int"] == 0).sum()),
        "synthetic_count": int((manifest["label_int"] == 1).sum()),
        "split_counts": manifest["split"].value_counts().to_dict(),
        "duplicate_group_count": duplicate_group_count,
        "duplicate_rows_before_split": duplicate_rows_before_split,
        "duplicate_rows_removed_before_split": duplicate_rows_removed,
        "perceptual_hash_threshold": int(config.perceptual_hash_threshold),
    }
    save_json(summary, config.output_dir / "summary.json")
    LOGGER.info("Wrote dataset manifest to %s", manifest_path)
    LOGGER.info("Dataset summary: %s", summary)
    return manifest


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    load_module_env(MODULE_ROOT)
    set_global_seed(getattr(args, "random_seed", 42))

    if args.command == "build":
        config = replace(
            DatasetBuildConfig(),
            output_dir=args.output_dir,
            real_target=args.real_target,
            synthetic_target=args.synthetic_target,
            golden_set_size=args.golden_set_size,
            validation_fraction=args.validation_fraction,
            test_fraction=args.test_fraction,
            random_seed=args.random_seed,
            jpeg_quality_min=args.jpeg_quality_min,
            jpeg_quality_max=args.jpeg_quality_max,
            real_providers=args.real_providers or DatasetBuildConfig().real_providers,
            synthetic_backends=args.synthetic_backends or DatasetBuildConfig().synthetic_backends,
            perceptual_hash_threshold=args.perceptual_hash_threshold,
        )
        start = time.time()
        build_dataset(
            config,
            skip_real_download=args.skip_real_download,
            skip_synthetic_generation=args.skip_synthetic_generation,
            strict_targets=args.strict_targets,
        )
        LOGGER.info("Dataset build completed in %.1f seconds", time.time() - start)


if __name__ == "__main__":
    main()
