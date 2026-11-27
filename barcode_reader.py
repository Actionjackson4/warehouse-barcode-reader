#!/usr/bin/env python3
"""Read barcodes and shelf location codes from a warehouse photo.

Usage:
    python barcode_reader.py path/to/photo.jpg
    python barcode_reader.py path/to/photo.jpg --json
    python barcode_reader.py path/to/photo.jpg --annotate annotated.jpg

On macOS, install the zbar C library first:
    brew install zbar
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps


def _configure_zbar_library_path() -> None:
    """Help pyzbar find Homebrew's libzbar on Apple Silicon Macs."""
    brew_lib = "/opt/homebrew/lib"
    if not os.path.isdir(brew_lib):
        return
    current = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
    parts = [p for p in current.split(":") if p]
    if brew_lib not in parts:
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join([brew_lib, *parts])


_configure_zbar_library_path()

from pyzbar import pyzbar  # noqa: E402
import zxingcpp  # noqa: E402

LOCATION_RE = re.compile(r"\b[A-Z]\d+-[A-Z]\d+-\d[LR]\b")
PALLET_HRI_RE = re.compile(r"\b\d{2}-\d{6}\b")
HYPHEN_ID_RE = re.compile(r"^[A-Z0-9]{2,12}(?:-[A-Z0-9]{2,12})+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LEVEL_RE = re.compile(r"^LEVEL", re.I)

_OCR_ENGINE = None


@dataclass(frozen=True)
class BarcodeHit:
    data: str
    format: str
    x: int
    y: int
    width: int
    height: int
    engine: str
    scale: float

    @property
    def area(self) -> int:
        return max(self.width, 0) * max(self.height, 0)

    def to_dict(self) -> dict:
        return {
            "data": self.data,
            "format": self.format,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "engine": self.engine,
        }


def load_image(source: str | Path | np.ndarray) -> np.ndarray:
    """Load a BGR OpenCV image from a path or return a copy of an array."""
    if isinstance(source, np.ndarray):
        if source.ndim == 2:
            return cv2.cvtColor(source, cv2.COLOR_GRAY2BGR)
        if source.shape[2] == 4:
            return cv2.cvtColor(source, cv2.COLOR_BGRA2BGR)
        return source.copy()

    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(f"Image not found: {path}")

    with Image.open(path) as pil_image:
        rgb = np.array(ImageOps.exif_transpose(pil_image).convert("RGB"))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def _normalize_format(fmt: object) -> str:
    return str(fmt).upper().replace(" ", "").replace("_", "")


def _scale_point(x: float, y: float, scale: float) -> tuple[int, int]:
    return int(round(x / scale)), int(round(y / scale))


def _hits_from_pyzbar(image: np.ndarray, scale: float) -> list[BarcodeHit]:
    hits: list[BarcodeHit] = []
    for symbol in pyzbar.decode(image):
        data = symbol.data.decode("utf-8", errors="replace").strip()
        if not data:
            continue
        left, top, width, height = symbol.rect
        x, y = _scale_point(left, top, scale)
        hits.append(
            BarcodeHit(
                data=data,
                format=_normalize_format(symbol.type),
                x=x,
                y=y,
                width=max(int(round(width / scale)), 0),
                height=max(int(round(height / scale)), 0),
                engine="pyzbar",
                scale=scale,
            )
        )
    return hits


def _hits_from_zxing(image: np.ndarray, scale: float) -> list[BarcodeHit]:
    hits: list[BarcodeHit] = []
    for symbol in zxingcpp.read_barcodes(image):
        if not getattr(symbol, "valid", True):
            continue
        data = (symbol.text or "").strip()
        if not data:
            continue
        pos = symbol.position
        xs = [pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x]
        ys = [pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y]
        x0, y0 = _scale_point(min(xs), min(ys), scale)
        x1, y1 = _scale_point(max(xs), max(ys), scale)
        hits.append(
            BarcodeHit(
                data=data,
                format=_normalize_format(symbol.format),
                x=x0,
                y=y0,
                width=max(x1 - x0, 0),
                height=max(y1 - y0, 0),
                engine="zxing",
                scale=scale,
            )
        )
    return hits


def _decode_gray(gray: np.ndarray, scale: float) -> list[BarcodeHit]:
    return _hits_from_zxing(gray, scale) + _hits_from_pyzbar(gray, scale)


def _choose_scales(gray: np.ndarray) -> list[float]:
    """Upscale small drone/phone frames so thin Code 128 bars are readable."""
    min_side = min(gray.shape[:2])
    scales = [1.0]
    if min_side < 1800:
        scales.append(2.0)
    if min_side < 1200:
        scales.append(3.0)
    return scales


def _run_scales(gray: np.ndarray, scales: list[float]) -> list[BarcodeHit]:
    hits: list[BarcodeHit] = []
    for scale in scales:
        if scale == 1.0:
            scaled = gray
        else:
            scaled = cv2.resize(
                gray,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_CUBIC,
            )
        hits.extend(_decode_gray(scaled, scale))
    return hits


def _enhance_gray(gray: np.ndarray) -> np.ndarray:
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    return clahe.apply(gray)


def _rotate_bound(image: np.ndarray, angle: float) -> tuple[np.ndarray, np.ndarray]:
    height, width = image.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cos = abs(matrix[0, 0])
    sin = abs(matrix[0, 1])
    new_w = int(height * sin + width * cos)
    new_h = int(height * cos + width * sin)
    matrix[0, 2] += new_w / 2.0 - center[0]
    matrix[1, 2] += new_h / 2.0 - center[1]
    rotated = cv2.warpAffine(
        image,
        matrix,
        (new_w, new_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return rotated, matrix


def _map_hit_through_rotation(
    hit: BarcodeHit,
    matrix: np.ndarray,
    scale: float,
) -> BarcodeHit:
    inverse = cv2.invertAffineTransform(matrix)
    corners = np.array(
        [
            [hit.x, hit.y],
            [hit.x + hit.width, hit.y],
            [hit.x + hit.width, hit.y + hit.height],
            [hit.x, hit.y + hit.height],
        ],
        dtype=np.float32,
    )
    mapped = cv2.transform(corners.reshape(1, -1, 2), inverse)[0] / scale
    xs, ys = mapped[:, 0], mapped[:, 1]
    x0, y0 = int(round(xs.min())), int(round(ys.min()))
    x1, y1 = int(round(xs.max())), int(round(ys.max()))
    return BarcodeHit(
        data=hit.data,
        format=hit.format,
        x=x0,
        y=y0,
        width=max(x1 - x0, 0),
        height=max(y1 - y0, 0),
        engine=hit.engine,
        scale=hit.scale,
    )


def _engine_rank(engine: str) -> int:
    return {"zxing": 3, "pyzbar": 2, "ocr": 1}.get(engine, 0)


def _merge_hits(hits: list[BarcodeHit]) -> list[BarcodeHit]:
    best: dict[str, BarcodeHit] = {}
    for hit in hits:
        current = best.get(hit.data)
        if current is None:
            best[hit.data] = hit
            continue
        better_engine = _engine_rank(hit.engine) > _engine_rank(current.engine)
        same_engine_bigger = (
            _engine_rank(hit.engine) == _engine_rank(current.engine)
            and hit.area > current.area
        )
        if better_engine or same_engine_bigger:
            best[hit.data] = hit
    return sorted(best.values(), key=lambda item: (item.y, item.x, item.data))


def _find_barcode_regions(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Return (x, y, w, h) boxes that look like short 1D barcodes."""
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    grad = cv2.convertScaleAbs(cv2.Sobel(blur, cv2.CV_16S, 1, 0, ksize=3))
    _, thresh = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    closed = cv2.morphologyEx(
        thresh,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (21, 3)),
        iterations=2,
    )
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    regions: list[tuple[int, int, int, int]] = []
    height, width = gray.shape[:2]
    for contour in contours:
        x, y, box_w, box_h = cv2.boundingRect(contour)
        if box_w < 50 or not 8 <= box_h <= 45:
            continue
        if box_w / max(box_h, 1) < 2.8:
            continue
        if box_w > width * 0.7:
            continue
        regions.append((x, y, box_w, box_h))
    regions.sort(key=lambda item: item[1])
    return regions


def _decode_regions(gray: np.ndarray) -> list[BarcodeHit]:
    hits: list[BarcodeHit] = []
    height, width = gray.shape[:2]
    for x, y, box_w, box_h in _find_barcode_regions(gray):
        pad_x, pad_y = 8, 4
        x0, y0 = max(0, x - pad_x), max(0, y - pad_y)
        x1, y1 = min(width, x + box_w + pad_x), min(height, y + box_h + pad_y)
        crop = gray[y0:y1, x0:x1]
        if crop.size == 0:
            continue
        found_here = False
        for scale in (4.0, 6.0, 8.0):
            scaled = cv2.resize(
                crop,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_CUBIC,
            )
            decoded_hits = _decode_gray(scaled, 1.0)
            for decoded in decoded_hits:
                hits.append(
                    BarcodeHit(
                        data=decoded.data,
                        format=decoded.format,
                        x=x0,
                        y=y0,
                        width=x1 - x0,
                        height=y1 - y0,
                        engine=decoded.engine,
                        scale=scale,
                    )
                )
                found_here = True
            if found_here:
                break
    return hits


def _ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from rapidocr_onnxruntime import RapidOCR

        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _box_to_rect(box: list[list[float]]) -> tuple[int, int, int, int]:
    xs = [point[0] for point in box]
    ys = [point[1] for point in box]
    x0, y0 = int(min(xs)), int(min(ys))
    x1, y1 = int(max(xs)), int(max(ys))
    return x0, y0, max(x1 - x0, 0), max(y1 - y0, 0)


def _extract_codes(text: str) -> list[str]:
    cleaned = text.strip().upper().replace(" ", "")
    if not cleaned or LEVEL_RE.match(cleaned) or DATE_RE.match(cleaned):
        return []

    codes: list[str] = []
    codes.extend(LOCATION_RE.findall(cleaned))
    codes.extend(PALLET_HRI_RE.findall(cleaned))
    if HYPHEN_ID_RE.fullmatch(cleaned) and any(ch.isdigit() for ch in cleaned):
        codes.append(cleaned)

    unique: list[str] = []
    for code in codes:
        if code not in unique:
            unique.append(code)
    return unique


def _ocr_hits(bgr: np.ndarray) -> list[BarcodeHit]:
    result, _elapsed = _ocr_engine()(bgr)
    hits: list[BarcodeHit] = []
    for item in result or []:
        box, text, conf = item
        if conf < 0.7:
            continue
        x, y, width, height = _box_to_rect(box)
        for code in _extract_codes(text):
            hits.append(
                BarcodeHit(
                    data=code,
                    format="OCR",
                    x=x,
                    y=y,
                    width=width,
                    height=height,
                    engine="ocr",
                    scale=1.0,
                )
            )
    return hits


def _decode_above_text(gray: np.ndarray, text_hits: list[BarcodeHit]) -> list[BarcodeHit]:
    """Try reading the 1D bars printed directly above a location code."""
    hits: list[BarcodeHit] = []
    height, width = gray.shape[:2]
    for text in text_hits:
        bar_h = max(text.height, 16)
        x0 = max(0, text.x - 8)
        x1 = min(width, text.x + text.width + 8)
        y1 = max(0, text.y - 2)
        y0 = max(0, y1 - int(bar_h * 1.6))
        crop = gray[y0:y1, x0:x1]
        if crop.size == 0 or crop.shape[0] < 8:
            continue
        scaled = cv2.resize(crop, None, fx=8, fy=8, interpolation=cv2.INTER_CUBIC)
        for decoded in _decode_gray(scaled, 1.0):
            hits.append(
                BarcodeHit(
                    data=decoded.data,
                    format=decoded.format,
                    x=x0,
                    y=y0,
                    width=x1 - x0,
                    height=y1 - y0,
                    engine=decoded.engine,
                    scale=8.0,
                )
            )
    return hits


def read_barcodes(
    source: str | Path | np.ndarray,
    *,
    try_rotations: bool = True,
    use_ocr: bool = True,
) -> list[BarcodeHit]:
    """Return unique barcodes / location codes found in an image or frame."""
    bgr = load_image(source)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    scales = _choose_scales(gray)

    hits = _run_scales(gray, scales)
    hits.extend(_decode_regions(gray))

    ocr_hits: list[BarcodeHit] = []
    if use_ocr:
        ocr_hits = _ocr_hits(bgr)
        hits.extend(_decode_above_text(gray, ocr_hits))
        hits.extend(ocr_hits)

    if hits or not try_rotations:
        return _merge_hits(hits)

    enhanced = _enhance_gray(gray)
    rotation_scale = 2.0 if min(gray.shape[:2]) < 1800 else 1.0
    working = (
        cv2.resize(
            enhanced,
            None,
            fx=rotation_scale,
            fy=rotation_scale,
            interpolation=cv2.INTER_CUBIC,
        )
        if rotation_scale != 1.0
        else enhanced
    )
    for angle in (-15.0, -8.0, 8.0, 15.0):
        rotated, matrix = _rotate_bound(working, angle)
        for hit in _decode_gray(rotated, 1.0):
            hits.append(_map_hit_through_rotation(hit, matrix, rotation_scale))
        if hits:
            break

    return _merge_hits(hits)


def annotate_image(source: str | Path | np.ndarray, hits: list[BarcodeHit]) -> np.ndarray:
    canvas = load_image(source)
    for hit in hits:
        pt1 = (hit.x, hit.y)
        pt2 = (hit.x + hit.width, hit.y + hit.height)
        color = (0, 220, 0) if hit.engine != "ocr" else (0, 180, 255)
        cv2.rectangle(canvas, pt1, pt2, color, 2)
        label = f"{hit.data} ({hit.format})"
        text_origin = (hit.x, max(hit.y - 8, 16))
        cv2.putText(
            canvas,
            label,
            text_origin,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            2,
            cv2.LINE_AA,
        )
    return canvas


def _print_text(hits: list[BarcodeHit]) -> None:
    if not hits:
        print("No barcodes found.")
        return
    width = max(len(hit.data) for hit in hits)
    for hit in hits:
        location = f"{hit.x},{hit.y} {hit.width}x{hit.height}" if hit.area else "location unknown"
        print(f"{hit.data:<{width}}  {hit.format:<12}  {hit.engine:<6}  {location}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read barcodes from a warehouse shelf or pallet photo."
    )
    parser.add_argument("image", help="Path to a photo containing a barcode")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    parser.add_argument(
        "--annotate",
        metavar="PATH",
        help="Save a copy of the photo with barcode boxes drawn on it",
    )
    parser.add_argument(
        "--no-rotate",
        action="store_true",
        help="Skip tilted-label retries (faster, slightly less robust)",
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="Skip reading printed location text under the barcode",
    )
    args = parser.parse_args(argv)

    try:
        hits = read_barcodes(
            args.image,
            try_rotations=not args.no_rotate,
            use_ocr=not args.no_ocr,
        )
    except FileNotFoundError as exc:
        print(exc, file=sys.stderr)
        return 2

    if args.json:
        print(
            json.dumps(
                {
                    "image": args.image,
                    "count": len(hits),
                    "barcodes": [hit.to_dict() for hit in hits],
                },
                indent=2,
            )
        )
    else:
        _print_text(hits)

    if args.annotate:
        annotated = annotate_image(args.image, hits)
        out_path = Path(args.annotate)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(out_path), annotated):
            print(f"Could not write annotated image: {out_path}", file=sys.stderr)
            return 2
        if not args.json:
            print(f"Annotated image saved to {out_path}")

    return 0 if hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
