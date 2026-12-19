# /// script
# requires-python = ">=3.11"
# dependencies = ["pillow>=10"]
# ///
"""Validate a full-size still. Optionally compare decoded pixels or extract a 1:1 crop."""

import argparse
from functools import reduce
import hashlib
import json
from pathlib import Path
import sys

from PIL import Image, ImageChops


def read_still(path, expected=None):
    # Pillow downconverts 16-bit RGB to 8-bit on load. Do not misreport equality.
    with path.open("rb") as source:
        header = source.read(26)
        if header[:8] != b"\x89PNG\r\n\x1a\n" or header[24:26] not in (b"\x08\x02", b"\x08\x06"):
            raise ValueError(f"{path}: expected an 8-bit RGB or RGBA PNG")
        source.seek(-12, 2)
        if source.read() != b"\0\0\0\0IEND\xaeB`\x82":
            raise ValueError(f"{path}: missing or invalid PNG ending")
    with Image.open(path, formats=["PNG"]) as img:
        if img.n_frames != 1:
            raise ValueError(f"{path}: expected one frame")
        if expected is not None and img.size != expected:
            raise ValueError(f"{path}: got {img.size}, expected {expected}")
        img.verify()
    with Image.open(path, formats=["PNG"]) as img:
        rgba = img.convert("RGBA")
    ranges = rgba.getextrema()
    if ranges[3][1] == 0 or all(low == high for low, high in ranges):
        raise ValueError(f"{path}: fully transparent or uniform output")
    return rgba


def compare(first, second):
    if first.size != second.size:
        raise ValueError("Comparison requires matching dimensions")
    diff = ImageChops.difference(first, second)
    # Include RGB-only changes even when the two alpha planes match.
    maximum = reduce(ImageChops.lighter, diff.split())
    box = maximum.getbbox()
    return {
        "changed_pixels": first.width * first.height - maximum.histogram()[0],
        "max_channel_delta": maximum.getextrema()[1],
        "changed_box": list(box) if box else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--size", metavar="WIDTHxHEIGHT")
    parser.add_argument("--compare", type=Path, help="Measure differences without judging them")
    parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
    parser.add_argument("--out", type=Path, help="New PNG for --crop")
    args = parser.parse_args()
    if bool(args.crop) != bool(args.out):
        parser.error("Use --crop X Y W H and --out NEW.png together")
    expected = tuple(map(int, args.size.split("x"))) if args.size else None
    rgba = read_still(args.image, expected)
    report = {
        "size": rgba.size,
        "rgba_sha256": hashlib.sha256(rgba.tobytes()).hexdigest(),
        "rgba_ranges": rgba.getextrema(),
    }
    if args.compare:
        report["comparison"] = compare(rgba, read_still(args.compare, rgba.size))
    if args.crop:
        x, y, w, h = args.crop
        if args.out.suffix.lower() != ".png" or not (
            0 <= x < x + w <= rgba.width and 0 <= y < y + h <= rgba.height
        ):
            parser.error("Use an in-bounds crop and a new .png path")
        report["crop_box"] = box = (x, y, x + w, y + h)
        crop = rgba.crop(box)
        crop.info.clear()
        with args.out.open("xb") as stream:
            crop.save(stream, format="PNG")
    print(json.dumps(report))


if __name__ == "__main__":
    try:
        main()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as error:
        sys.exit(str(error))
