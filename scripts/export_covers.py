#!/usr/bin/env python3
"""Export three already-composed cover layouts to sRGB JPG and PNG on macOS."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


SPECS = (
    ("portrait", "竖版_3x4_1080x1440", 1080, 1440),
    ("landscape", "横版_4x3_1440x1080", 1440, 1080),
    ("wide", "宽屏_16x9_1920x1080", 1920, 1080),
)
SRGB = Path("/System/Library/ColorSync/Profiles/sRGB Profile.icc")
RATIO_TOLERANCE = 0.015


def run_sips(sips, *arguments):
    result = subprocess.run(
        [sips, *map(str, arguments)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ValueError(f"sips failed: {detail}")
    return result.stdout


def inspect_image(sips, path):
    output = run_sips(
        sips, "-g", "pixelWidth", "-g", "pixelHeight",
        "-g", "format", "-g", "profile", path,
    )
    props = {}
    for line in output.splitlines()[1:]:
        key, separator, value = line.strip().partition(": ")
        if separator:
            props[key] = value
    try:
        return (
            int(props["pixelWidth"]), int(props["pixelHeight"]),
            props["format"].lower(), props.get("profile", ""),
        )
    except (KeyError, ValueError) as error:
        raise ValueError(f"Cannot read image properties: {path}") from error


def verify_export(sips, path, width, height, image_format):
    w, h, kind, profile = inspect_image(sips, path)
    if (w, h, kind) != (width, height, image_format) or "srgb" not in profile.lower():
        raise ValueError(f"Unexpected export properties for {path}: {w}x{h}, {kind}, {profile}")


def check_archive(archive):
    if archive.is_symlink() or (archive.exists() and not archive.is_dir()):
        raise ValueError(f"PNG archive must be a directory inside the destination: {archive}")


def export_covers(args):
    sips = shutil.which("sips")
    if not sips or not SRGB.is_file():
        raise ValueError("This exporter requires macOS sips and the system sRGB profile.")
    name = args.name.strip()
    if name in {"", ".", ".."} or any(ch in "/\\:" or ord(ch) < 32 for ch in name):
        raise ValueError("--name needs a filename prefix without a path.")

    destination = args.out_dir.expanduser().resolve()
    archive = destination / "PNG原图"
    check_archive(archive)
    jobs = []
    for role, label, width, height in SPECS:
        source = getattr(args, role).expanduser().resolve()
        if not source.is_file():
            raise ValueError(f"{role} input does not exist: {source}")
        w, h, _, _ = inspect_image(sips, source)
        if min(w, h) <= 0 or abs((w * height) / (h * width) - 1) > RATIO_TOLERANCE:
            raise ValueError(
                f"{role} input is {w}x{h}; expected the composition to match "
                f"{width}x{height}. Reframe before export: {source}"
            )
        basename = f"{name}_{label}"
        png = archive / f"{basename}.png"
        jpg = destination / f"{basename}.jpg"
        for target in (png, jpg):
            if target.exists() or target.is_symlink():
                raise FileExistsError(f"Output already exists: {target}. Use a new version name.")
        jobs.append((role, width, height, source, png, jpg))

    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".cover-export-", dir=destination) as scratch:
        scratch = Path(scratch)
        staged = []
        for role, width, height, source, png, jpg in jobs:
            temp_png, temp_jpg = scratch / png.name, scratch / jpg.name
            run_sips(
                sips, "--matchTo", SRGB, "-s", "format", "png",
                "-z", height, width, source, "--out", temp_png,
            )
            run_sips(
                sips, "-s", "format", "jpeg", "-s", "formatOptions", 93,
                temp_png, "--out", temp_jpg,
            )
            verify_export(sips, temp_png, width, height, "png")
            verify_export(sips, temp_jpg, width, height, "jpeg")
            staged.extend(((temp_png, png), (temp_jpg, jpg)))

        check_archive(archive)
        archive.mkdir(exist_ok=True)
        published = []
        try:
            for source, target in staged:
                # Linking within the destination volume refuses to replace an existing file.
                os.link(source, target)
                published.append(target)
        except OSError:
            for path in reversed(published):
                path.unlink()
            raise

    return [
        {"version": role, "width": width, "height": height, "jpg": str(jpg), "png": str(png)}
        for role, width, height, _, png, jpg in jobs
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path, help="Current video's output folder")
    parser.add_argument("--name", required=True, help="Filename prefix")
    for role, _, _, _ in SPECS:
        parser.add_argument(f"--{role}", required=True, type=Path, help=f"Composed {role} cover")
    args = parser.parse_args()
    try:
        outputs = export_covers(args)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(outputs, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
