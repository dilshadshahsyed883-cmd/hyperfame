"""Project-local queue and non-destructive image finishing."""
from pathlib import Path
import re
import shutil
import filecmp
import json
from tempfile import mkdtemp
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
    # Only user/legacy root images; automated downloads use a separate cache.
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




def prepare_downloaded_image(source, project):
    """Publish a real Ratio Studio output; WebP always becomes a valid JPEG.

    Do not remove the source here: manual finishing is non-destructive.
    The automatic download pipeline owns its temporary sources and cleans them
    after successful publication. Portraits retain their dimensions.
    """
    from tempfile import TemporaryDirectory
    from hyperfame.modules.ai_video_studio.engines.ratio_studio import save_output

    project = Path(project).resolve()
    source = Path(source)
    if source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(project):
        raise ValueError("Downloaded image must be inside the project.")
    destination = project / "Clips"
    if destination.is_symlink() or destination.resolve().parent != project:
        raise ValueError("Clips must be inside the project.")
    destination.mkdir(exist_ok=True)
    suffix = ".jpg" if source.suffix.lower() == ".webp" else source.suffix.lower()

    with TemporaryDirectory(prefix=".image-finish-", dir=project) as work:
        work = Path(work)
        candidate = work / ("finished" + suffix)
        ratio_source = source
        if source.suffix.lower() == ".webp":
            # Ratio Studio copies portrait inputs byte-for-byte. Convert those
            # first so a portrait WebP can never be mislabeled as a JPG.
            with Image.open(source) as raw:
                image = ImageOps.exif_transpose(raw)
                if image.width < image.height:
                    rgba = image.convert("RGBA")
                    rgb = Image.new("RGB", rgba.size, "white")
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                    ratio_source = work / "converted.jpg"
                    rgb.save(ratio_source, format="JPEG", quality=95)
        save_output(ratio_source, candidate, 50, 50, 100)
        with Image.open(candidate) as check:
            check.verify()
            if suffix == ".jpg" and check.format != "JPEG":
                raise ValueError("Invalid JPEG output.")

        # Publish collision-safe and reuse identical finished images on retries.
        number = 0
        while True:
            counter = "" if number == 0 else f"_{number}"
            target = destination / f"{source.stem}{counter}{suffix}"
            try:
                with target.open("xb") as handle:
                    try:
                        with candidate.open("rb") as stream:
                            shutil.copyfileobj(stream, handle)
                    except BaseException:
                        handle.close()
                        target.unlink(missing_ok=True)
                        raise
                return target
            except FileExistsError:
                if not target.is_symlink() and target.is_file() and filecmp.cmp(target, candidate, shallow=False):
                    return target
                number += 1


def _restore_prepared_hashes(project, quality):
    """Keep duplicate detection across jobs after their original bytes are deleted."""
    if not hasattr(quality, "hashes"):
        return
    clips = project / "Clips"
    if clips.is_symlink() or not clips.is_dir():
        return
    for report in project.glob("image-sources-*.json"):
        if report.is_symlink() or not report.is_file():
            continue
        try:
            for row in json.loads(report.read_text(encoding="utf-8")):
                digest = row.get("sha256", "")
                prepared = row.get("prepared_file", "")
                if not re.fullmatch(r"[0-9a-f]{64}", digest) or not prepared:
                    continue
                path = project / prepared
                if path.is_file() and not path.is_symlink() and path.resolve().parent == clips:
                    quality.hashes.add(bytes.fromhex(digest))
        except (OSError, ValueError, TypeError, AttributeError):
            continue


def download_prepared_images(keyword, count, project, *, workers=4, quality=None,
                             cancel_event=None, progress=None, log=print, max_pages=100):
    """Download to a private cache and remove each source only after publication."""
    import crawler
    import downloader

    project = Path(project).resolve()
    quality = quality if quality is not None else downloader.ImageQuality(project, 450, 800, "any")
    _restore_prepared_hashes(project, quality)
    cache_root = project / "cache"
    if cache_root.is_symlink() or cache_root.resolve().parent != project:
        raise ValueError("Image cache must be inside the project.")
    cache_root.mkdir(exist_ok=True)
    cache = Path(mkdtemp(prefix="image-download-", dir=cache_root))
    prefix = re.sub(r"[^A-Za-z0-9._-]+", "_", keyword).strip("._")[:48] or "image"
    outputs, failures = [], []
    downloaded = 0
    try:
        for page, batch in enumerate(crawler.iter_bing_image_batches(
                keyword, safe_mode=True, max_pages=max_pages, cancel_event=cancel_event, log=log), 1):
            if (cancel_event is not None and cancel_event.is_set()) or len(outputs) >= count:
                break
            paths = []
            source_start = len(quality.sources)
            downloader.download_images(batch, str(cache), file_prefix=f"{prefix}_{page:03d}",
                                       concurrency=workers, timeout=15, target=count-len(outputs),
                                       saved_paths=paths, cancel_event=cancel_event, log=log, quality=quality)
            sources = {row["file"]: row for row in quality.sources[source_start:]}
            for raw in paths:
                downloaded += 1
                source = Path(raw)
                row = sources.get(source.name)
                try:
                    if source.is_symlink() or source.resolve().parent != cache:
                        raise ValueError("Unexpected source outside the image cache.")
                    if row is not None:
                        row["cache_file"] = source.relative_to(project).as_posix()
                    target = prepare_downloaded_image(source, project)
                    if not target.is_file() or target.is_symlink() or target.resolve().parent != project / "Clips":
                        raise ValueError("Final image was not published to Clips.")
                    with Image.open(target) as check:
                        check.verify()
                    outputs.append(str(target))
                    if row is not None:
                        row["prepared_file"] = target.relative_to(project).as_posix()
                    log(f"Ready: {target.name}")
                    try:
                        source.unlink()
                    except OSError as exc:
                        failures.append({"source": str(source), "error": f"Cache cleanup: {exc}"})
                        if row is not None:
                            row["cleanup_error"] = str(exc)
                        log(f"Cache cleanup failed: {source.name}: {exc}")
                except Exception as exc:
                    failures.append({"source": str(source), "error": str(exc)})
                    if row is not None:
                        row["processing_error"] = str(exc)
                    log(f"Finishing failed: {source.name}: {exc}")
                if progress:
                    progress(len(outputs), count)
            # Finish the batch already downloaded even if cancellation was requested.
    finally:
        # Never recursively delete: failed sources remain recoverable, and other
        # cache jobs or user files must not be affected.
        try:
            cache.rmdir()
        except OSError:
            log(f"Unprocessed originals retained: {cache}")
    return {"outputs": outputs, "downloaded": downloaded, "failed": failures}
