import argparse
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import joblib
import numpy as np
import pandas as pd
from PIL import Image
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score

from .config import MODULE_ROOT
from .utils import ensure_dir, load_module_env, now_utc_iso, save_json


LOGGER = logging.getLogger("fraud_detection_cascade.modeling")
DEFAULT_OPENCLIP_MODEL = "ViT-L-14"
DEFAULT_OPENCLIP_PRETRAINED = "openai"
DEFAULT_VIT_MODEL = "google/vit-base-patch16-224"


def configure_logging(verbose: bool):
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    for logger_name in ["urllib3", "httpx", "httpcore", "PIL", "pydot"]:
        logging.getLogger(logger_name).setLevel(logging.INFO if verbose else logging.WARNING)


def build_parser():
    parser = argparse.ArgumentParser(description="Train or run local fraud detectors.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    train_openclip = subparsers.add_parser("train-openclip", help="Train OpenCLIP embeddings + logistic regression.")
    train_openclip.add_argument("--manifest", type=Path, required=True)
    train_openclip.add_argument("--artifact-dir", type=Path, required=True)
    train_openclip.add_argument("--image-path-col", default=None)
    train_openclip.add_argument("--batch-size", type=int, default=32)
    train_openclip.add_argument("--model-name", default=DEFAULT_OPENCLIP_MODEL)
    train_openclip.add_argument("--pretrained", default=DEFAULT_OPENCLIP_PRETRAINED)
    train_openclip.add_argument("--max-iter", type=int, default=2000)
    train_openclip.add_argument("--verbose", action="store_true")

    embed_manifest = subparsers.add_parser("embed-manifest", help="Precompute OpenCLIP embeddings for any image manifest.")
    embed_manifest.add_argument("--manifest", type=Path, required=True)
    embed_manifest.add_argument("--output-dir", type=Path, required=True)
    embed_manifest.add_argument("--image-path-col", default=None)
    embed_manifest.add_argument("--batch-size", type=int, default=32)
    embed_manifest.add_argument("--model-name", default=DEFAULT_OPENCLIP_MODEL)
    embed_manifest.add_argument("--pretrained", default=DEFAULT_OPENCLIP_PRETRAINED)
    embed_manifest.add_argument("--verbose", action="store_true")

    train_vit = subparsers.add_parser("train-vit", help="Fine-tune the ViT classifier head.")
    train_vit.add_argument("--manifest", type=Path, required=True)
    train_vit.add_argument("--artifact-dir", type=Path, required=True)
    train_vit.add_argument("--image-path-col", default=None)
    train_vit.add_argument("--model-name", default=DEFAULT_VIT_MODEL)
    train_vit.add_argument("--epochs", type=int, default=3)
    train_vit.add_argument("--batch-size", type=int, default=16)
    train_vit.add_argument("--learning-rate", type=float, default=5e-4)
    train_vit.add_argument("--verbose", action="store_true")

    return parser


def _infer_image_path_col(frame: pd.DataFrame, image_path_col: str | None) -> str:
    if image_path_col and image_path_col in frame.columns:
        return image_path_col
    for candidate in ["processed_path", "cached_path", "raw_path", "local_path"]:
        if candidate in frame.columns:
            return candidate
    raise ValueError("Could not infer an image path column from the manifest.")


def _infer_id_col(frame: pd.DataFrame) -> str:
    for candidate in ["image_id", "image_key", "listing_key"]:
        if candidate in frame.columns:
            return candidate
    return frame.columns[0]


def load_manifest(manifest_path: Path, image_path_col: str | None = None, require_labels: bool = True) -> tuple[pd.DataFrame, str, str]:
    frame = pd.read_csv(manifest_path)
    path_col = _infer_image_path_col(frame, image_path_col)
    id_col = _infer_id_col(frame)
    frame = frame.copy()
    frame[path_col] = frame[path_col].fillna("").astype(str)
    frame = frame[frame[path_col].str.len() > 0].copy()
    frame = frame[frame[path_col].map(lambda value: Path(value).exists())].reset_index(drop=True)
    if require_labels and "label_int" not in frame.columns:
        if "label" in frame.columns:
            frame["label_int"] = frame["label"].map({"real": 0, "synthetic": 1})
        else:
            raise ValueError("Manifest must contain label_int or label for supervised training.")
    return frame, path_col, id_col


def _require_openclip():
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    try:
        import open_clip
        import torch
    except Exception as exc:
        raise RuntimeError(
            "OpenCLIP training requires torch and open-clip-torch. "
            "Install fraud_detection_cascade/requirements.txt first."
        ) from exc
    return open_clip, torch


def _require_transformers():
    os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
    try:
        import torch
        from transformers import AutoImageProcessor, ViTForImageClassification
    except Exception as exc:
        raise RuntimeError(
            "ViT training requires torch and transformers. "
            "Install fraud_detection_cascade/requirements.txt first."
        ) from exc
    return torch, AutoImageProcessor, ViTForImageClassification


def _preferred_device(torch_module) -> str:
    if getattr(torch_module.backends, "mps", None) and torch_module.backends.mps.is_available():
        return "mps"
    if torch_module.cuda.is_available():
        return "cuda"
    return "cpu"


def _image_paths_and_labels(frame: pd.DataFrame, path_col: str, id_col: str) -> tuple[list[Path], np.ndarray, list[str]]:
    paths = [Path(value) for value in frame[path_col].astype(str).tolist()]
    labels = frame["label_int"].to_numpy(dtype=int) if "label_int" in frame.columns else np.zeros(len(paths), dtype=int)
    ids = frame[id_col].astype(str).tolist()
    return paths, labels, ids


def _compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "precision": float(precision_score(y_true, y_pred, zero_division=0)),
        "recall": float(recall_score(y_true, y_pred, zero_division=0)),
        "f1": float(f1_score(y_true, y_pred, zero_division=0)),
    }


def _prepare_openclip(model_name: str, pretrained: str):
    open_clip, torch = _require_openclip()
    device = _preferred_device(torch)
    model, _, preprocess = open_clip.create_model_and_transforms(model_name, pretrained=pretrained)
    model = model.to(device)
    model.eval()
    return open_clip, torch, model, preprocess, device


def compute_openclip_embeddings(
    image_paths: list[Path],
    batch_size: int,
    model_name: str,
    pretrained: str,
) -> np.ndarray:
    _, torch, model, preprocess, device = _prepare_openclip(model_name, pretrained)
    batches: list[np.ndarray] = []
    for start in range(0, len(image_paths), batch_size):
        batch_paths = image_paths[start : start + batch_size]
        images = [preprocess(Image.open(path).convert("RGB")) for path in batch_paths]
        tensor_batch = torch.stack(images).to(device)
        with torch.no_grad():
            features = model.encode_image(tensor_batch)
            features = features / features.norm(dim=-1, keepdim=True)
        batches.append(features.detach().cpu().numpy())
    return np.vstack(batches) if batches else np.empty((0, 0), dtype=np.float32)


def compute_openclip_embeddings_with_bundle(
    image_paths: list[Path],
    batch_size: int,
    bundle: tuple,
) -> np.ndarray:
    _, torch, model, preprocess, device = bundle
    batches: list[np.ndarray] = []
    for start in range(0, len(image_paths), batch_size):
        batch_paths = image_paths[start : start + batch_size]
        images = [preprocess(Image.open(path).convert("RGB")) for path in batch_paths]
        tensor_batch = torch.stack(images).to(device)
        with torch.no_grad():
            features = model.encode_image(tensor_batch)
            features = features / features.norm(dim=-1, keepdim=True)
        batches.append(features.detach().cpu().numpy())
    return np.vstack(batches) if batches else np.empty((0, 0), dtype=np.float32)


def _prediction_frame(frame: pd.DataFrame, id_col: str, y_true: np.ndarray, positive_prob: np.ndarray, split_col: str = "split") -> pd.DataFrame:
    prediction = (positive_prob >= 0.5).astype(int)
    confidence = np.maximum(positive_prob, 1.0 - positive_prob)
    output = pd.DataFrame(
        {
            id_col: frame[id_col].astype(str).tolist(),
            "y_true": y_true,
            "local_positive_prob": positive_prob,
            "local_prediction": prediction,
            "local_confidence": confidence,
        }
    )
    if split_col in frame.columns:
        output["split"] = frame[split_col].astype(str).tolist()
    return output


def train_openclip_logreg(
    manifest_path: Path,
    artifact_dir: Path,
    image_path_col: str | None,
    batch_size: int,
    model_name: str,
    pretrained: str,
    max_iter: int,
):
    frame, path_col, id_col = load_manifest(manifest_path, image_path_col=image_path_col, require_labels=True)
    paths, labels, _ = _image_paths_and_labels(frame, path_col, id_col)
    features = compute_openclip_embeddings(paths, batch_size=batch_size, model_name=model_name, pretrained=pretrained)

    if "split" not in frame.columns:
        raise ValueError("Manifest must contain split assignments for train-openclip.")

    train_mask = frame["split"].astype(str).eq("train").to_numpy()
    val_mask = frame["split"].astype(str).eq("val").to_numpy()
    test_mask = frame["split"].astype(str).isin(["test", "golden"]).to_numpy()

    classifier = LogisticRegression(max_iter=max_iter, class_weight="balanced")
    classifier.fit(features[train_mask], labels[train_mask])

    positive_prob = classifier.predict_proba(features)[:, 1]
    prediction_frame = _prediction_frame(frame, id_col=id_col, y_true=labels, positive_prob=positive_prob)

    metrics = {
        split_name: _compute_metrics(
            prediction_frame.loc[mask, "y_true"].to_numpy(),
            prediction_frame.loc[mask, "local_prediction"].to_numpy(),
        )
        for split_name, mask in {
            "train": train_mask,
            "val": val_mask,
            "test": test_mask,
        }.items()
        if int(mask.sum()) > 0
    }

    artifact_dir = ensure_dir(artifact_dir)
    np.savez_compressed(artifact_dir / "openclip_embeddings.npz", embeddings=features, ids=frame[id_col].astype(str).to_numpy())
    joblib.dump(classifier, artifact_dir / "classifier.joblib")
    prediction_frame.to_csv(artifact_dir / "predictions.csv", index=False)
    metadata = {
        "model_type": "openclip_logreg",
        "model_name": model_name,
        "pretrained": pretrained,
        "image_path_col": path_col,
        "id_col": id_col,
        "created_at": now_utc_iso(),
    }
    save_json(metadata, artifact_dir / "metadata.json")
    save_json(metrics, artifact_dir / "metrics.json")
    LOGGER.info("OpenCLIP + LR metrics: %s", metrics)
    return prediction_frame, metrics


def embed_manifest(
    manifest_path: Path,
    output_dir: Path,
    image_path_col: str | None,
    batch_size: int,
    model_name: str,
    pretrained: str,
):
    frame, path_col, id_col = load_manifest(manifest_path, image_path_col=image_path_col, require_labels=False)
    paths = [Path(value) for value in frame[path_col].astype(str).tolist()]
    embeddings = compute_openclip_embeddings(paths, batch_size=batch_size, model_name=model_name, pretrained=pretrained)
    output_dir = ensure_dir(output_dir)
    np.savez_compressed(output_dir / "embeddings.npz", embeddings=embeddings, ids=frame[id_col].astype(str).to_numpy())
    index_frame = frame[[id_col, path_col]].copy()
    index_frame.to_csv(output_dir / "embedding_index.csv", index=False)
    save_json(
        {
            "model_name": model_name,
            "pretrained": pretrained,
            "count": int(len(index_frame)),
            "id_col": id_col,
            "image_path_col": path_col,
            "created_at": now_utc_iso(),
        },
        output_dir / "embedding_metadata.json",
    )
    LOGGER.info("Saved %s embeddings to %s", len(index_frame), output_dir)
    return output_dir


class _VitDataset:
    def __init__(self, frame: pd.DataFrame, path_col: str):
        self.frame = frame.reset_index(drop=True)
        self.path_col = path_col

    def __len__(self) -> int:
        return len(self.frame)

    def __getitem__(self, index: int):
        row = self.frame.iloc[index]
        image = Image.open(row[self.path_col]).convert("RGB")
        label = int(row["label_int"])
        return image, label


def train_vit_head(
    manifest_path: Path,
    artifact_dir: Path,
    image_path_col: str | None,
    model_name: str,
    epochs: int,
    batch_size: int,
    learning_rate: float,
):
    torch, AutoImageProcessor, ViTForImageClassification = _require_transformers()
    frame, path_col, id_col = load_manifest(manifest_path, image_path_col=image_path_col, require_labels=True)
    if "split" not in frame.columns:
        raise ValueError("Manifest must contain split assignments for train-vit.")

    device = _preferred_device(torch)
    processor = AutoImageProcessor.from_pretrained(model_name)
    model = ViTForImageClassification.from_pretrained(model_name, num_labels=2, ignore_mismatched_sizes=True)
    for name, parameter in model.named_parameters():
        parameter.requires_grad = name.startswith("classifier")
    model = model.to(device)

    train_frame = frame[frame["split"].astype(str) == "train"].reset_index(drop=True)
    val_frame = frame[frame["split"].astype(str) == "val"].reset_index(drop=True)
    test_frame = frame[frame["split"].astype(str).isin(["test", "golden"])].reset_index(drop=True)

    def collate(batch):
        images, labels = zip(*batch)
        encoded = processor(images=list(images), return_tensors="pt")
        encoded["labels"] = torch.tensor(labels)
        return encoded

    train_loader = torch.utils.data.DataLoader(_VitDataset(train_frame, path_col), batch_size=batch_size, shuffle=True, collate_fn=collate)
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=learning_rate)

    model.train()
    for epoch in range(epochs):
        running_loss = 0.0
        for batch in train_loader:
            labels = batch.pop("labels").to(device)
            batch = {key: value.to(device) for key, value in batch.items()}
            optimizer.zero_grad()
            outputs = model(**batch, labels=labels)
            outputs.loss.backward()
            optimizer.step()
            running_loss += float(outputs.loss.item())
        LOGGER.info("ViT epoch %s/%s loss %.4f", epoch + 1, epochs, running_loss / max(len(train_loader), 1))

    def predict(split_frame: pd.DataFrame) -> np.ndarray:
        if split_frame.empty:
            return np.array([])
        loader = torch.utils.data.DataLoader(_VitDataset(split_frame, path_col), batch_size=batch_size, shuffle=False, collate_fn=collate)
        positive_prob_batches = []
        model.eval()
        with torch.no_grad():
            for batch in loader:
                labels = batch.pop("labels")
                del labels
                batch = {key: value.to(device) for key, value in batch.items()}
                logits = model(**batch).logits
                probs = torch.softmax(logits, dim=-1)[:, 1]
                positive_prob_batches.append(probs.detach().cpu().numpy())
        return np.concatenate(positive_prob_batches) if positive_prob_batches else np.array([])

    full_positive_prob = np.zeros(len(frame), dtype=float)
    split_masks = {
        "train": frame["split"].astype(str) == "train",
        "val": frame["split"].astype(str) == "val",
        "test": frame["split"].astype(str).isin(["test", "golden"]),
    }
    for split_name, split_frame in [("train", train_frame), ("val", val_frame), ("test", test_frame)]:
        probs = predict(split_frame)
        full_positive_prob[split_masks[split_name].to_numpy()] = probs

    labels = frame["label_int"].to_numpy(dtype=int)
    prediction_frame = _prediction_frame(frame, id_col=id_col, y_true=labels, positive_prob=full_positive_prob)
    metrics = {
        split_name: _compute_metrics(
            prediction_frame.loc[mask, "y_true"].to_numpy(),
            prediction_frame.loc[mask, "local_prediction"].to_numpy(),
        )
        for split_name, mask in split_masks.items()
        if int(mask.sum()) > 0
    }

    artifact_dir = ensure_dir(artifact_dir)
    model.save_pretrained(artifact_dir / "vit_model")
    processor.save_pretrained(artifact_dir / "vit_processor")
    prediction_frame.to_csv(artifact_dir / "predictions.csv", index=False)
    metadata = {
        "model_type": "vit_head",
        "model_name": model_name,
        "image_path_col": path_col,
        "id_col": id_col,
        "created_at": now_utc_iso(),
    }
    save_json(metadata, artifact_dir / "metadata.json")
    save_json(metrics, artifact_dir / "metrics.json")
    LOGGER.info("ViT head metrics: %s", metrics)
    return prediction_frame, metrics


@dataclass
class LocalFraudDetector:
    model_type: str
    artifact_dir: Path
    metadata: dict
    classifier: object | None = None
    openclip_bundle: tuple | None = None
    vit_bundle: tuple | None = None

    @classmethod
    def from_artifact_dir(cls, artifact_dir: Path):
        artifact_dir = Path(artifact_dir)
        metadata = json.loads((artifact_dir / "metadata.json").read_text(encoding="utf-8"))
        model_type = metadata["model_type"]
        if model_type == "openclip_logreg":
            classifier = joblib.load(artifact_dir / "classifier.joblib")
            openclip_bundle = _prepare_openclip(metadata["model_name"], metadata["pretrained"])
            return cls(model_type=model_type, artifact_dir=artifact_dir, metadata=metadata, classifier=classifier, openclip_bundle=openclip_bundle)
        if model_type == "vit_head":
            torch, AutoImageProcessor, ViTForImageClassification = _require_transformers()
            device = _preferred_device(torch)
            processor = AutoImageProcessor.from_pretrained(artifact_dir / "vit_processor")
            model = ViTForImageClassification.from_pretrained(artifact_dir / "vit_model").to(device)
            model.eval()
            return cls(model_type=model_type, artifact_dir=artifact_dir, metadata=metadata, vit_bundle=(torch, processor, model, device))
        raise ValueError(f"Unsupported artifact model type: {model_type}")

    def predict_paths(self, image_paths: list[Path], batch_size: int = 32) -> pd.DataFrame:
        if self.model_type == "openclip_logreg":
            embeddings = compute_openclip_embeddings_with_bundle(
                image_paths=image_paths,
                batch_size=batch_size,
                bundle=self.openclip_bundle,
            )
            positive_prob = self.classifier.predict_proba(embeddings)[:, 1]
        elif self.model_type == "vit_head":
            torch, processor, model, device = self.vit_bundle
            positive_probs = []
            for start in range(0, len(image_paths), batch_size):
                batch_paths = image_paths[start : start + batch_size]
                images = [Image.open(path).convert("RGB") for path in batch_paths]
                inputs = processor(images=images, return_tensors="pt")
                inputs = {key: value.to(device) for key, value in inputs.items()}
                with torch.no_grad():
                    logits = model(**inputs).logits
                    positive_probs.append(torch.softmax(logits, dim=-1)[:, 1].detach().cpu().numpy())
            positive_prob = np.concatenate(positive_probs) if positive_probs else np.array([])
        else:
            raise ValueError(f"Unsupported model type: {self.model_type}")

        prediction = (positive_prob >= 0.5).astype(int)
        confidence = np.maximum(positive_prob, 1.0 - positive_prob)
        return pd.DataFrame(
            {
                "image_path": [str(path) for path in image_paths],
                "local_positive_prob": positive_prob,
                "local_prediction": prediction,
                "local_confidence": confidence,
            }
        )


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(getattr(args, "verbose", False))
    load_module_env(MODULE_ROOT)

    if args.command == "train-openclip":
        train_openclip_logreg(
            manifest_path=args.manifest,
            artifact_dir=args.artifact_dir,
            image_path_col=args.image_path_col,
            batch_size=args.batch_size,
            model_name=args.model_name,
            pretrained=args.pretrained,
            max_iter=args.max_iter,
        )
    elif args.command == "embed-manifest":
        embed_manifest(
            manifest_path=args.manifest,
            output_dir=args.output_dir,
            image_path_col=args.image_path_col,
            batch_size=args.batch_size,
            model_name=args.model_name,
            pretrained=args.pretrained,
        )
    elif args.command == "train-vit":
        train_vit_head(
            manifest_path=args.manifest,
            artifact_dir=args.artifact_dir,
            image_path_col=args.image_path_col,
            model_name=args.model_name,
            epochs=args.epochs,
            batch_size=args.batch_size,
            learning_rate=args.learning_rate,
        )


if __name__ == "__main__":
    main()
