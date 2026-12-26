"""Standalone PNG <-> HEIF converter. No Forma or PDF dependencies."""

import argparse
import io
import sys
from pathlib import Path

import pillow_heif
from PIL import Image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--quality", type=int, default=88, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--limit", type=int, default=0, help="Target encoded bytes. Best effort.")
    args = parser.parse_args()
    pillow_heif.register_heif_opener()
    Image.MAX_IMAGE_PIXELS = 60_000_000
    if not 0 < args.source.stat().st_size <= 512 * 1024**2:
        raise ValueError("Unsupported file size")
    with Image.open(args.source, formats=["HEIF", "PNG"]) as im:
        if im.width * im.height > Image.MAX_IMAGE_PIXELS or max(im.size) > 60000:
            raise ValueError("Image too large")
        target = "PNG" if im.format == "HEIF" else "HEIF"
        if args.destination.suffix.lower() not in ([".png"] if target == "PNG" else [".heic", ".heif"]):
            raise ValueError("Expected output: " + target)
        meta = {k: im.info[k] for k in ("exif", "icc_profile") if im.info.get(k)}

        def encode(quality):
            buf = io.BytesIO()
            im.save(buf, format=target, quality=quality, **meta)
            return buf.getvalue()

        best = encode(args.quality)
        if target == "HEIF" and args.limit and len(best) > args.limit:
            low, high = 1, args.quality - 1
            while low <= high:
                mid = (low + high) // 2
                data = encode(mid)
                if len(data) <= args.limit:
                    best = data
                    low = mid + 1
                else:
                    if len(data) < len(best):
                        best = data
                    high = mid - 1
        with args.destination.open("xb") as f:
            f.write(best)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        if sys.stderr:
            print(str(exc), file=sys.stderr)
        raise SystemExit(1)
