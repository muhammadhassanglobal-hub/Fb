from __future__ import annotations

import hashlib
import random
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageEnhance, ImageOps

from backend.app.config import PROCESSED_UPLOADS_DIR


@dataclass
class ProcessedImageResult:
    source_path: str
    output_path: str
    orig_sha256: str
    new_sha256: str
    orig_dhash: str
    new_dhash: str
    dhash_hamming_distance: int
    width: int
    height: int
    applied_crop_pct: float
    applied_rotation_deg: float
    applied_brightness: float
    applied_contrast: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ImageHashModifier:
    """
    Production image variation & perceptual hash modifier using Pillow + OpenCV.
    1. Strips 100% EXIF, GPS, XMP, and camera metadata via clean RGB pixel reconstruction.
    2. Applies imperceptible asymmetric crop, micro-rotation, gamma/brightness balance,
       and micro border noise so both cryptographic SHA-256 and perceptual dHash change
       reliably for multi-city & relist listings without hurting buyer visual quality.
    """

    def __init__(self, output_dir: Path = PROCESSED_UPLOADS_DIR) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def compute_sha256(file_path: Path) -> str:
        digest = hashlib.sha256()
        with file_path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
        """Compute 64-bit difference perceptual hash (dHash) as a 16-char hex string."""
        gray = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = np.asarray(gray, dtype=np.int16)
        diff = pixels[:, 1:] > pixels[:, :-1]
        bit_string = "".join("1" if val else "0" for val in diff.flatten())
        return f"{int(bit_string, 2):016x}"

    @staticmethod
    def hamming_distance(hex_hash_a: str, hex_hash_b: str) -> int:
        val_a = int(hex_hash_a, 16)
        val_b = int(hex_hash_b, 16)
        return (val_a ^ val_b).bit_count()

    def process_for_listing(
        self,
        source_image_path: str | Path,
        seed_key: str = "",
        target_max_dim: int = 1600,
    ) -> ProcessedImageResult:
        src_path = Path(source_image_path)
        if not src_path.exists():
            raise FileNotFoundError(f"Source image not found: {src_path}")

        orig_sha = self.compute_sha256(src_path)
        rng = random.Random(f"{seed_key}:{uuid.uuid4().hex}")

        with Image.open(src_path) as raw_im:
            oriented = ImageOps.exif_transpose(raw_im)
            rgb_orig = oriented.convert("RGB")
            orig_dhash = self.compute_dhash(rgb_orig)

            # Create clean metadata-free pixel buffer
            arr = np.array(rgb_orig, dtype=np.uint8)

        # 1. Micro-rotation (±0.35 to ±0.85 deg) with center crop safety using OpenCV
        h, w = arr.shape[:2]
        rotation_deg = rng.choice([-1.0, 1.0]) * rng.uniform(0.35, 0.85)
        center = (w / 2.0, h / 2.0)
        rot_matrix = cv2.getRotationMatrix2D(center, rotation_deg, 1.02)
        rotated = cv2.warpAffine(
            arr,
            rot_matrix,
            (w, h),
            flags=cv2.INTER_LANCZOS4,
            borderMode=cv2.BORDER_REFLECT_101,
        )

        # 2. Asymmetric edge-safe crop (1.8% to 3.8% per side)
        crop_top_pct = rng.uniform(0.018, 0.036)
        crop_bottom_pct = rng.uniform(0.018, 0.036)
        crop_left_pct = rng.uniform(0.018, 0.038)
        crop_right_pct = rng.uniform(0.018, 0.038)

        y1 = max(1, int(h * crop_top_pct))
        y2 = min(h - 1, int(h * (1.0 - crop_bottom_pct)))
        x1 = max(1, int(w * crop_left_pct))
        x2 = min(w - 1, int(w * (1.0 - crop_right_pct)))

        if y2 - y1 > 64 and x2 - x1 > 64:
            cropped = rotated[y1:y2, x1:x2]
        else:
            cropped = rotated

        # 3. Subtle spatial luminescence gradient + micro Gaussian grain (±1.5 intensity)
        ch, cw = cropped.shape[:2]
        grad_x = np.linspace(
            rng.uniform(0.982, 0.995), rng.uniform(1.005, 1.018), cw, dtype=np.float32
        )
        grad_y = np.linspace(
            rng.uniform(0.985, 0.996), rng.uniform(1.004, 1.016), ch, dtype=np.float32
        )
        illum_map = np.outer(grad_y, grad_x)[:, :, np.newaxis]

        np_rng = np.random.default_rng(rng.randint(1, 2**31 - 1))
        noise = np_rng.normal(0.0, 1.35, size=cropped.shape).astype(np.float32)

        varied = np.clip(cropped.astype(np.float32) * illum_map + noise, 0, 255).astype(np.uint8)
        clean_pil = Image.fromarray(varied, mode="RGB")

        # 4. Resize within optimal FB Marketplace HD bounds (preserving aspect ratio)
        if max(clean_pil.size) > target_max_dim:
            clean_pil.thumbnail((target_max_dim, target_max_dim), Image.Resampling.LANCZOS)
        else:
            # Slight 1-3 px dimension shift while preserving sharp detail
            dw = max(64, clean_pil.width - rng.randint(1, 3))
            dh = max(64, clean_pil.height - rng.randint(1, 3))
            clean_pil = clean_pil.resize((dw, dh), Image.Resampling.LANCZOS)

        # 5. Subtle brightness & contrast enhancement
        brightness_factor = round(rng.uniform(0.975, 1.03), 4)
        contrast_factor = round(rng.uniform(0.98, 1.035), 4)
        clean_pil = ImageEnhance.Brightness(clean_pil).enhance(brightness_factor)
        clean_pil = ImageEnhance.Contrast(clean_pil).enhance(contrast_factor)
        clean_pil = ImageEnhance.Color(clean_pil).enhance(rng.uniform(0.985, 1.025))

        new_dhash = self.compute_dhash(clean_pil)
        hamming = self.hamming_distance(orig_dhash, new_dhash)

        # Guarantee perceptual hash distance >= 1 even on nearly uniform studio backgrounds
        if hamming == 0:
            arr_fix = np.array(clean_pil, dtype=np.float32)
            ramp = np.linspace(-4.0, 4.0, arr_fix.shape[1], dtype=np.float32)[np.newaxis, :, np.newaxis]
            clean_pil = Image.fromarray(np.clip(arr_fix + ramp, 0, 255).astype(np.uint8), mode="RGB")
            new_dhash = self.compute_dhash(clean_pil)
            hamming = self.hamming_distance(orig_dhash, new_dhash)

        safe_prefix = "".join(c if c.isalnum() else "_" for c in (seed_key or "item"))[:32]
        out_filename = f"{safe_prefix}_{uuid.uuid4().hex[:10]}.jpg"
        out_path = self.output_dir / out_filename

        jpeg_quality = rng.randint(91, 95)
        # Save without any EXIF/ICC metadata blocks
        clean_pil.save(out_path, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)

        new_sha = self.compute_sha256(out_path)
        avg_crop_pct = round(
            ((crop_top_pct + crop_bottom_pct + crop_left_pct + crop_right_pct) / 4.0) * 100.0, 2
        )

        return ProcessedImageResult(
            source_path=str(src_path),
            output_path=str(out_path),
            orig_sha256=orig_sha,
            new_sha256=new_sha,
            orig_dhash=orig_dhash,
            new_dhash=new_dhash,
            dhash_hamming_distance=hamming,
            width=clean_pil.width,
            height=clean_pil.height,
            applied_crop_pct=avg_crop_pct,
            applied_rotation_deg=round(rotation_deg, 3),
            applied_brightness=brightness_factor,
            applied_contrast=contrast_factor,
        )

    def batch_process_for_listing(
        self, image_paths: list[str], seed_key: str
    ) -> tuple[list[str], list[dict[str, Any]]]:
        processed_paths: list[str] = []
        hash_records: list[dict[str, Any]] = []
        for idx, path in enumerate(image_paths):
            res = self.process_for_listing(path, seed_key=f"{seed_key}_img{idx}")
            processed_paths.append(res.output_path)
            hash_records.append(res.to_dict())
        return processed_paths, hash_records


image_modifier = ImageHashModifier()
