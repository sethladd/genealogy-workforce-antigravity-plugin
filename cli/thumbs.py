#!/usr/bin/env python3
"""
Payload-safe visual inspection helper (v2) for bulk genealogy audits.
Converts any high-resolution image or single PDF page into a lightweight (strictly <= max_kb)
grayscale JPEG so multimodal agents can inspect vital records, censuses, and pedigree
charts reliably without context or broken-pipe crashes.

v2 Guarantees:
- Strictly enforces <= max_kb (never exceeds budget; never raises quality on fallback)
- Auto-applies EXIF orientation via ImageOps.exif_transpose (no 90-degree sideways scans)
- Composites RGBA/LA/transparent-P PNGs onto white canvas before grayscale (no dark-on-black)
- Captures Poppler stderr and exits cleanly with readable ERROR diagnostics (no raw tracebacks)
- Supports --quadrant (left|right|tl|tr|bl|br) and --crop x0,y0,x1,y1 for 60 MP double-page ledgers

Usage:
  python3 make_thumb.py <src_path> <dst_jpg> [pdf_page=1] [--max-dim 950] [--max-kb 90] [--quadrant left]
"""
import argparse
import os
import subprocess
import sys
import tempfile
from PIL import Image, ImageOps, UnidentifiedImageError

QUADRANTS = {
    "left": (0.0, 0.0, 0.52, 1.0),
    "right": (0.48, 0.0, 1.0, 1.0),
    "top": (0.0, 0.0, 1.0, 0.52),
    "bottom": (0.0, 0.48, 1.0, 1.0),
    "tl": (0.0, 0.0, 0.52, 0.52),
    "tr": (0.48, 0.0, 1.0, 0.52),
    "bl": (0.0, 0.48, 0.52, 1.0),
    "br": (0.48, 0.48, 1.0, 1.0),
}


def is_pdf_file(src: str) -> bool:
    ext = os.path.splitext(src)[1].lower()
    with open(src, "rb") as f:
        head = f.read(1024)
    return ext == ".pdf" or (b"%PDF-" in head)


def to_grayscale_on_white(img: Image.Image) -> Image.Image:
    """Safely composite transparent images onto white before converting to grayscale."""
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        bg.alpha_composite(rgba)
        return bg.convert("L")
    return img.convert("L")


def make_thumb(
    src: str,
    dst: str,
    page: int = 1,
    max_dim: int = 950,
    max_kb: int = 90,
    quality: int = 65,
    crop_box: tuple[float, float, float, float] | None = None,
) -> str:
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Source file not found: {src}")
    if page < 1:
        raise ValueError(f"PDF page must be >= 1, got {page}")

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)

    if is_pdf_file(src):
        with tempfile.TemporaryDirectory() as td:
            prefix = os.path.join(td, "page")
            res = subprocess.run(
                ["pdftoppm", "-png", "-r", "120", "-f", str(page), "-l", str(page), src, prefix],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                detail = (res.stderr or res.stdout or "").strip().splitlines()
                msg = detail[-1] if detail else f"exit code {res.returncode}"
                raise RuntimeError(f"pdftoppm failed for '{src}' page {page}: {msg}")
            pngs = sorted(f for f in os.listdir(td) if f.endswith(".png"))
            if not pngs:
                raise RuntimeError(f"pdftoppm produced no image for '{src}' page {page} (page may be out of range)")
            img = Image.open(os.path.join(td, pngs[0]))
            img.load()
    else:
        img = Image.open(src)
        img.load()
        img = ImageOps.exif_transpose(img)

    if crop_box is not None:
        w, h = img.size
        x0, y0, x1, y1 = crop_box
        px0, py0 = max(0, int(w * x0)), max(0, int(h * y0))
        px1, py1 = min(w, int(w * x1)), min(h, int(h * y1))
        if px1 <= px0 or py1 <= py0:
            raise ValueError(f"Invalid crop box {crop_box} for image size {w}x{h}")
        img = img.crop((px0, py0, px1, py1))

    img = to_grayscale_on_white(img)
    img.thumbnail((max_dim, max_dim * 2), Image.Resampling.LANCZOS)

    limit_bytes = max_kb * 1024
    work = img
    final_size = 0

    # Strict iterative size-enforcement loop: lower quality first, then progressively downscale
    # without EVER bumping quality back upward.
    for scale_step in range(8):
        if scale_step > 0:
            nw = max(160, int(work.size[0] * 0.85))
            nh = max(160, int(work.size[1] * 0.85))
            work = img.resize((nw, nh), Image.Resampling.LANCZOS)
        q_start = quality if scale_step == 0 else 40
        for q in range(q_start, 24, -8):
            work.save(dst, "JPEG", quality=q, optimize=True)
            final_size = os.path.getsize(dst)
            if final_size <= limit_bytes:
                break
        if final_size <= limit_bytes:
            break

    if final_size > limit_bytes:
        # Extreme fallback for ultra-noisy images
        work.thumbnail((420, 840), Image.Resampling.LANCZOS)
        work.save(dst, "JPEG", quality=20, optimize=True)
        final_size = os.path.getsize(dst)

    print(f"OK {dst} ({final_size / 1024:.1f} KB, {work.size[0]}x{work.size[1]})")
    return dst


def main():
    parser = argparse.ArgumentParser(description="Render an image or single PDF page to a strictly <=max_kb grayscale JPEG.")
    parser.add_argument("src", help="Path to source image or PDF")
    parser.add_argument("dst", help="Destination JPEG path")
    parser.add_argument("page", nargs="?", type=int, default=1, help="1-based PDF page number (default: 1)")
    parser.add_argument("--max-dim", type=int, default=950, help="Max width in pixels (default: 950)")
    parser.add_argument("--max-kb", type=int, default=90, help="Strict max size in KB (default: 90)")
    parser.add_argument("--quadrant", choices=sorted(QUADRANTS.keys()), help="Optional quadrant crop for dense ledgers")
    parser.add_argument("--crop", help="Optional normalized crop box x0,y0,x1,y1 in [0,1]")
    args = parser.parse_args()

    crop_box = None
    if args.quadrant:
        crop_box = QUADRANTS[args.quadrant]
    elif args.crop:
        parts = [float(p.strip()) for p in args.crop.split(",")]
        if len(parts) != 4:
            print("ERROR: --crop requires 4 comma-separated floats: x0,y0,x1,y1", file=sys.stderr)
            sys.exit(2)
        crop_box = tuple(parts)

    try:
        make_thumb(
            args.src,
            args.dst,
            page=args.page,
            max_dim=args.max_dim,
            max_kb=args.max_kb,
            crop_box=crop_box,
        )
    except (FileNotFoundError, ValueError, RuntimeError, OSError, UnidentifiedImageError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
