from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence


MODULE_ROOT = Path(__file__).resolve().parent
DEFAULT_ARTIFACT_ROOT = MODULE_ROOT / "artifacts"


@dataclass
class DatasetBuildConfig:
    output_dir: Path = DEFAULT_ARTIFACT_ROOT / "dataset"
    real_target: int = 500
    synthetic_target: int = 500
    golden_set_size: int = 100
    validation_fraction: float = 0.15
    test_fraction: float = 0.15
    random_seed: int = 42
    jpeg_quality_min: int = 70
    jpeg_quality_max: int = 90
    brightness_jitter: float = 0.18
    contrast_jitter: float = 0.18
    crop_fraction_min: float = 0.88
    real_providers: Sequence[str] = field(default_factory=lambda: ["pexels", "unsplash"])
    synthetic_backends: Sequence[str] = field(default_factory=lambda: ["sdxl", "sd15"])
    perceptual_hash_threshold: int = 4


@dataclass
class EvaluationConfig:
    api_cost_per_image: float = 0.01
    epsilon_min: float = 0.0
    epsilon_max: float = 0.50
    epsilon_steps: int = 51
    retain_fraction_of_api_f1: float = 0.98
    positive_label: int = 1


@dataclass
class UnifiedAuditConfig:
    unified_csv: Path
    artifact_dir: Path
    output_dir: Path
    epsilon: float = 0.08
    image_url_column: str = "primary_image"
    id_columns: Sequence[str] = field(default_factory=lambda: ["lineage_id", "source_uid", "url"])


@dataclass
class RawImagePrecomputeConfig:
    output_dir: Path = DEFAULT_ARTIFACT_ROOT / "raw_precompute"
    raw_csv_paths: Sequence[Path] = field(
        default_factory=lambda: [
            Path("all_rentals.csv"),
            Path("PadMapper/all_rentals.csv"),
            Path("Trovit/all_rentals.csv"),
            Path("rew_rentals.csv"),
            Path("Craigslist/all_rentals.csv"),
            Path("Airbnb/all_rentals.csv"),
        ]
    )
    image_cache_dir: Path = DEFAULT_ARTIFACT_ROOT / "image_cache"
    download_timeout_seconds: int = 45
    max_download_workers: int = 8
    openclip_batch_size: int = 32
