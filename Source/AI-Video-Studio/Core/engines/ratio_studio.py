from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageOps, UnidentifiedImageError

TARGET_RATIO = 16 / 9
SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def open_oriented(path):
    image = Image.open(path)
    image = ImageOps.exif_transpose(image)
    return image.copy()


def is_supported_image(path):
    """Return True for any readable supported image, regardless of aspect ratio."""
    try:
        with Image.open(path) as raw:
            image = ImageOps.exif_transpose(raw)
            w, h = image.size
            if not w or not h:
                return False, None
            return True, w / h
    except (OSError, UnidentifiedImageError, ValueError):
        return False, None


def make_crop(image, x_position=50, y_position=50, zoom=100):
    """Ratio Studio crop logic: portrait unchanged; other ratios become 16:9."""
    image = ImageOps.exif_transpose(image)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
    width, height = image.size
    if width < height:
        return image.copy()
    base_crop_w = min(width, height * TARGET_RATIO)
    base_crop_h = base_crop_w / TARGET_RATIO
    factor = max(1.0, float(zoom) / 100.0)
    crop_w = min(width, base_crop_w / factor)
    crop_h = min(height, base_crop_h / factor)
    px = max(0.0, min(1.0, float(x_position) / 100.0))
    py = max(0.0, min(1.0, float(y_position) / 100.0))
    left = (width - crop_w) * px
    top = (height - crop_h) * py
    right = left + crop_w
    bottom = top + crop_h
    cropped = image.crop((round(left), round(top), round(right), round(bottom)))
    out_w = width
    out_h = max(1, round(out_w / TARGET_RATIO))
    return cropped.resize((out_w, out_h), Image.Resampling.LANCZOS)


def save_output(source_path, destination_path, x_position=50, y_position=50, zoom=100):
    """Export landscape/square as 16:9; copy portrait originals byte-for-byte."""
    source_path = Path(source_path)
    destination_path = Path(destination_path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if destination_path.exists():
        raise FileExistsError(f"Output already exists; not overwritten: {destination_path}")
    with Image.open(source_path) as raw:
        image = ImageOps.exif_transpose(raw)
        width, height = image.size
        if width < height:
            try:
                with source_path.open("rb") as src_file, destination_path.open("xb") as dst_file:
                    shutil.copyfileobj(src_file, dst_file)
                try:
                    shutil.copystat(source_path, destination_path)
                except OSError:
                    pass
            except Exception:
                if destination_path.exists():
                    try: destination_path.unlink()
                    except OSError: pass
                raise
            return "portrait-copied"
        info = dict(image.info)
        exif_obj = image.getexif()
        try:
            exif_obj[274] = 1
            exif_bytes = exif_obj.tobytes()
        except Exception:
            exif_bytes = info.get("exif")
        result = make_crop(image, x_position, y_position, zoom)
        ext = destination_path.suffix.lower()
        fmt = {".jpg":"JPEG", ".jpeg":"JPEG", ".png":"PNG", ".webp":"WEBP", ".bmp":"BMP", ".tif":"TIFF", ".tiff":"TIFF"}.get(ext, "JPEG")
        kwargs = {}
        if info.get("icc_profile"):
            kwargs["icc_profile"] = info["icc_profile"]
        if exif_bytes and fmt in ("JPEG", "PNG", "WEBP", "TIFF"):
            kwargs["exif"] = exif_bytes
        if fmt == "JPEG":
            if result.mode != "RGB":
                if result.mode == "RGBA":
                    bg = Image.new("RGB", result.size, "white")
                    bg.paste(result, mask=result.getchannel("A"))
                    result = bg
                else:
                    result = result.convert("RGB")
            kwargs.update({"quality":95, "optimize":True})
        elif fmt == "BMP":
            result = result.convert("RGB")
        try:
            with destination_path.open("xb") as output_file:
                result.save(output_file, format=fmt, **kwargs)
        except Exception:
            if destination_path.exists():
                try: destination_path.unlink()
                except OSError: pass
            raise
    return "converted-16:9"


def process_project_images(source_dir, output_dir=None, progress: Optional[Callable[[int, int, str], None]]=None):
    """Batch-process project images into a separate output tree without modifying sources.

    Recursively scans supported formats. Portrait images are copied byte-for-byte;
    landscape and square images are cropped to 16:9 using Ratio Studio defaults.
    Existing outputs are never overwritten. Returns a structured processing report.
    """
    source = Path(source_dir).expanduser().resolve()
    if not source.is_dir():
        raise NotADirectoryError(f"Project image source folder does not exist: {source}")
    output = Path(output_dir).expanduser().resolve() if output_dir else source / "ratio_output"
    if output == source or source in output.parents:
        # Output must be a child tree to preserve source structure; explicitly exclude it below.
        pass
    output.mkdir(parents=True, exist_ok=True)
    candidates=[]
    for path in source.rglob('*'):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        try:
            resolved=path.resolve()
            if output == resolved or output in resolved.parents:
                continue
        except OSError:
            continue
        ok, _ = is_supported_image(path)
        if ok:
            candidates.append(path)
    candidates.sort(key=lambda p: str(p).casefold())
    report={"source_dir":str(source),"output_dir":str(output),"discovered":len(candidates),"converted":0,"portrait_copied":0,"skipped_existing":0,"failed":[],"results":[]}
    total=len(candidates)
    for index, src in enumerate(candidates, start=1):
        relative=src.relative_to(source)
        dst=output / relative
        try:
            result=save_output(src,dst,50,50,100)
            report["converted" if result == "converted-16:9" else "portrait_copied"] += 1
            report["results"].append({"source":str(src),"output":str(dst),"status":result})
        except FileExistsError:
            report["skipped_existing"] += 1
            report["results"].append({"source":str(src),"output":str(dst),"status":"skipped-existing"})
        except Exception as exc:
            report["failed"].append({"source":str(src),"error":str(exc)})
        if progress:
            progress(index,total,str(src))
    return report
