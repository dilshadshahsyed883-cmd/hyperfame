"""Background image finishing and manual folder tools."""
import os
import shutil
import re
from pathlib import Path
from PIL import Image, ImageOps

TARGET_RATIO = 16 / 9
EXTENSIONS = {'.jpg', '.jpeg', '.webp', '.png', '.gif', '.bmp', '.tif', '.tiff', '.avif', '.heic', '.heif'}


def desktop_clips():
    if os.name == 'nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as key:
            desktop = os.path.expandvars(winreg.QueryValueEx(key, 'Desktop')[0])
    else:
        desktop = str(Path.home() / 'Desktop')
    return Path(desktop) / 'Clips'


def make_crop(image, x_position=50, y_position=50, zoom=100):
    """Preview the actual export: portrait stays unchanged; other ratios crop to 16:9."""
    image = ImageOps.exif_transpose(image)
    if image.mode not in ("RGB", "RGBA"):
        has_alpha = "A" in image.getbands() or "transparency" in image.info
        image = image.convert("RGBA" if has_alpha else "RGB")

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



def image_paths(folder, destination=None):
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise ValueError('Source folder does not exist')
    excluded = (destination or desktop_clips()).resolve()
    if folder == excluded:
        raise ValueError('Choose a source other than Desktop/Clips')
    return sorted((p for p in folder.rglob('*') if p.is_file()
                   and p.suffix.lower() in EXTENSIONS
                   and excluded not in p.resolve().parents), key=lambda p: str(p).casefold())


def to_jpg(source, log=print):
    source = Path(source)
    target = source.with_suffix('.jpg')
    try:
        handle = target.open('xb')
    except FileExistsError:
        log(f'Skipped (JPG already exists): {source.name}')
        return None
    try:
        with handle, Image.open(source) as raw:
            raw.seek(0)
            image = ImageOps.exif_transpose(raw).convert('RGBA')
            bg = Image.new('RGB', image.size, 'white')
            bg.paste(image, mask=image.getchannel('A'))
            bg.save(handle, format='JPEG', quality=95)
        with Image.open(target) as check:
            check.verify()
        with Image.open(target) as check:
            check.load()
        if target.stat().st_size == 0:
            raise ValueError('Empty JPG')
    except Exception:
        target.unlink(missing_ok=True)
        raise
    # A recycle failure keeps the valid JPG AND the original.
    try:
        from send2trash import send2trash
        send2trash(str(source.resolve()))
        log(f'JPG verified; WebP recycled: {source.name}')
    except Exception as exc:
        log(f'JPG verified; original retained (recycle failed): {source.name}: {exc}')
    return target


def collect_one(source, destination, group, ratio=False):
    destination.mkdir(parents=True, exist_ok=True)
    group = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(group)).strip().rstrip('. ')[:100] or 'Image'
    number = 1
    while True:
        target = destination / f'{group} {number}{source.suffix.lower()}'
        try:
            handle = target.open('xb')
            break
        except FileExistsError:
            number += 1
    try:
        with handle:
            if not ratio:
                with source.open('rb') as src:
                    shutil.copyfileobj(src, handle)
            else:
                with Image.open(source) as raw:
                    image = ImageOps.exif_transpose(raw)
                    if image.width < image.height:
                        with source.open('rb') as src:
                            shutil.copyfileobj(src, handle)
                    else:
                        result = make_crop(image, 50, 0, 100)
                        fmt = Image.registered_extensions().get(source.suffix.lower())
                        kwargs = {'quality': 95} if fmt in ('JPEG', 'WEBP') else {}
                        if fmt == 'JPEG' and result.mode != 'RGB':
                            bg = Image.new('RGB', result.size, 'white')
                            bg.paste(result, mask=result.getchannel('A') if result.mode == 'RGBA' else None)
                            result = bg
                        result.save(handle, format=fmt, **kwargs)
        return target
    except Exception:
        target.unlink(missing_ok=True)
        raise


def process_paths(paths, mode='finish', group=None, destination=None, log=print):
    destination = Path(destination) if destination is not None else desktop_clips()
    paths = list(paths)
    complete = failed = skipped = 0
    # If conversion creates a JPG which was also in the snapshot, process it once.
    seen = set()
    for index, source in enumerate(paths, 1):
        source = Path(source)
        try:
            if source.resolve() in seen:
                skipped += 1
                continue
            if mode in ('convert', 'finish') and source.suffix.lower() == '.webp':
                converted = to_jpg(source, log)
                if converted is None:
                    skipped += 1
                    continue
                source = converted
            seen.add(source.resolve())
            if mode != 'convert':
                target = collect_one(source, destination, group or source.parent.name, ratio=mode == 'finish')
                log(f'Exported: {target.name}')
            complete += 1
        except Exception as exc:
            failed += 1
            log(f'Failed; source retained: {source.name}: {exc}')
        log(f'Processing: {index}/{len(paths)}')
    summary = f'Finished: {complete} successful, {skipped} skipped, {failed} failed'
    log(summary)
    return summary

