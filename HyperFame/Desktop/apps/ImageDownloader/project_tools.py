"""Project-local queue and non-destructive image finishing."""
from pathlib import Path
import re
import shutil
import filecmp
from PIL import Image, ImageOps
from image_tools import make_crop


def parse_queue(text, default_count):
    jobs = []
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        keyword, sep, value = line.rpartition(',')
        if sep and re.fullmatch(r'[+-]?\d+', value.strip()):
            term, count = keyword.strip(), int(value)
        else:
            term, count = line, default_count
        if not term or not 1 <= count <= 1000:
            raise ValueError(f'Line {line_number}: enter a search term and count (1–1000).')
        jobs.append((term, count))
    if not jobs:
        raise ValueError('Enter at least one search term.')
    return jobs


def project_images(project):
    project = Path(project).resolve()
    clips = (project / 'Clips').resolve()
    # Raw downloads are at project root. Do not reprocess exported clips or app cache.
    return sorted(p for p in project.iterdir() if p.is_file() and not p.is_symlink()
                  and p.suffix.lower() in {'.jpg', '.jpeg', '.png', '.bmp', '.webp'}
                  and clips not in p.resolve().parents)


def finish_image(source, project, mode='finish', crop=(50, 0, 100)):
    """Copy to project/Clips, never overwrite or remove raw images."""
    source, project = Path(source), Path(project).resolve()
    destination = project / 'Clips'
    if destination.resolve().parent != project:
        raise ValueError('Clips must be inside the project')
    if mode not in {'finish', 'collect', 'convert'}:
        raise ValueError('Unknown processing mode')
    if mode == 'convert' and source.suffix.lower() != '.webp':
        return None
    extension = '.jpg' if mode == 'convert' or (mode == 'finish' and source.suffix.lower() == '.webp') else source.suffix.lower()
    destination.mkdir(exist_ok=True)
    number = 0
    while True:
        suffix = f'_{number}' if number else ''
        target = destination / f'{source.stem}{suffix}{extension}'
        try:
            handle = target.open('xb')
            break
        except FileExistsError:
            number += 1
    try:
        with handle:
            if mode == 'collect':
                with source.open('rb') as original:
                    shutil.copyfileobj(original, handle)
            else:
                with Image.open(source) as raw:
                    image = ImageOps.exif_transpose(raw)
                    if mode == 'finish':
                        image = make_crop(image, *crop)
                    if extension in {'.jpg', '.jpeg'}:
                        rgba = image.convert('RGBA')
                        image = Image.new('RGB', rgba.size, 'white')
                        image.paste(rgba, mask=rgba.getchannel('A'))
                        image.save(handle, format='JPEG', quality=95)
                    else:
                        image.save(handle, format=Image.registered_extensions()[extension])
        with Image.open(target) as check:
            check.verify()
        for existing in destination.iterdir():
            if existing == target or existing.is_symlink() or not existing.is_file():
                continue
            if existing.suffix.lower() == extension and (existing.stem == source.stem or existing.stem.startswith(source.stem + "_")) and filecmp.cmp(existing, target, shallow=False):
                target.unlink()
                return existing
        return target
    except Exception:
        target.unlink(missing_ok=True)
        raise

