#!/usr/bin/env python3
"""
Image Optimizer - Batch resize, convert, compress, WebP/AVIF conversion.
Production-ready image processing for web performance.
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageOps, ImageFilter
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

console = Console()
logger = logging.getLogger(__name__)

# Check for optional WebP/AVIF support
try:
    import pillow_avif
    HAS_AVIF = True
except ImportError:
    HAS_AVIF = False

try:
    import pillow_heif
    HAS_HEIF = True
except ImportError:
    HAS_HEIF = False


class ImageOptimizer:
    """
    Batch image optimizer with:
    - Resize with multiple strategies (fit, fill, stretch, thumbnail)
    - Format conversion (JPEG, PNG, WebP, AVIF, HEIF)
    - Lossy/lossless compression
    - Progressive JPEG
    - Strip metadata (EXIF, ICC)
    - Optimize for web (responsive images, srcset generation)
    - Batch processing with parallel execution
    - Preserve directory structure
    """

    def __init__(self, max_workers: int = 4):
        self.max_workers = max_workers

    # ========== Core Processing ==========

    def process(
        self,
        input_path: str,
        output_path: str,
        width: Optional[int] = None,
        height: Optional[int] = None,
        mode: str = "fit",  # fit, fill, stretch, thumbnail
        format: Optional[str] = None,  # jpeg, png, webp, avif, heif
        quality: int = 85,
        lossless: bool = False,
        progressive: bool = True,
        strip_metadata: bool = True,
        optimize: bool = True,
        background: Tuple[int, int, int] = (255, 255, 255),
        suffix: str = "",
        preserve_structure: bool = False,
    ) -> dict:
        """
        Process single image or batch of images.

        Args:
            input_path: Input file or directory
            output_path: Output file or directory
            width: Target width
            height: Target height
            mode: Resize mode
            format: Output format (None = keep original)
            quality: Quality 1-100 (for lossy formats)
            lossless: Use lossless compression (WebP/AVIF)
            progressive: Progressive JPEG
            strip_metadata: Remove EXIF, ICC profiles
            optimize: Enable Pillow optimization
            background: Background color for fill mode
            suffix: Suffix for output filenames
            preserve_structure: Preserve directory structure for batch
        """
        input_path = Path(input_path)
        output_path = Path(output_path)

        if input_path.is_file():
            return self._process_single(input_path, output_path, width, height, mode, format, quality,
                                       lossless, progressive, strip_metadata, optimize, background, suffix)
        else:
            return self._process_batch(input_path, output_path, width, height, mode, format, quality,
                                      lossless, progressive, strip_metadata, optimize, background, suffix, preserve_structure)

    def _process_single(
        self,
        input_file: Path,
        output_file: Path,
        width: Optional[int],
        height: Optional[int],
        mode: str,
        format: Optional[str],
        quality: int,
        lossless: bool,
        progressive: bool,
        strip_metadata: bool,
        optimize: bool,
        background: Tuple[int, int, int],
        suffix: str,
    ) -> dict:
        """Process a single image."""
        stats = {"processed": 0, "skipped": 0, "errors": 0, "original_size": 0, "output_size": 0}

        try:
            with Image.open(input_file) as img:
                stats["original_size"] = input_file.stat().st_size

                # Convert to RGB if saving as JPEG
                if format and format.lower() in ("jpeg", "jpg") and img.mode in ("RGBA", "LA", "P"):
                    # Create white background
                    bg = Image.new("RGB", img.size, background)
                    if img.mode == "P":
                        img = img.convert("RGBA")
                    bg.paste(img, mask=img.split()[-1] if img.mode in ("RGBA", "LA") else None)
                    img = bg
                elif format and format.lower() in ("webp", "avif", "heif") and img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA")

                # Resize if dimensions specified
                if width or height:
                    img = self._resize(img, width, height, mode, background)

                # Strip metadata
                if strip_metadata:
                    img = self._strip_metadata(img)

                # Determine output format
                out_format = format or input_file.suffix[1:].upper()
                if out_format == "JPG":
                    out_format = "JPEG"

                # Prepare save options
                save_kwargs = self._get_save_options(out_format, quality, lossless, progressive, optimize)

                # Ensure output directory exists
                output_file.parent.mkdir(parents=True, exist_ok=True)

                # Save
                img.save(output_file, format=out_format, **save_kwargs)
                stats["output_size"] = output_file.stat().st_size
                stats["processed"] = 1

        except Exception as e:
            logger.error(f"Failed to process {input_file}: {e}")
            stats["errors"] = 1

        return stats

    def _process_batch(
        self,
        input_dir: Path,
        output_dir: Path,
        width: Optional[int],
        height: Optional[int],
        mode: str,
        format: Optional[str],
        quality: int,
        lossless: bool,
        progressive: bool,
        strip_metadata: bool,
        optimize: bool,
        background: Tuple[int, int, int],
        suffix: str,
        preserve_structure: bool,
    ) -> dict:
        """Process batch of images."""
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # Find all images
        extensions = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif", ".gif"}
        if HAS_AVIF:
            extensions.add(".avif")
        if HAS_HEIF:
            extensions.add(".heic")
            extensions.add(".heif")

        image_files = []
        for ext in extensions:
            image_files.extend(input_dir.rglob(f"*{ext}"))
            image_files.extend(input_dir.rglob(f"*{ext.upper()}"))

        stats = {"processed": 0, "skipped": 0, "errors": 0, "original_size": 0, "output_size": 0, "files": []}

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Optimizing images...", total=len(image_files))

            with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
                futures = {}
                for img_file in image_files:
                    if preserve_structure:
                        rel_path = img_file.relative_to(input_dir)
                    else:
                        rel_path = img_file.name

                    out_file = output_dir / rel_path
                    if suffix:
                        out_file = out_file.with_stem(out_file.stem + suffix)
                    if format:
                        out_file = out_file.with_suffix(f".{format.lower()}")

                    future = executor.submit(
                        self._process_single,
                        img_file, out_file, width, height, mode, format, quality,
                        lossless, progressive, strip_metadata, optimize, background, suffix
                    )
                    futures[future] = img_file

                for future in as_completed(futures):
                    img_file = futures[future]
                    try:
                        result = future.result()
                        stats["processed"] += result["processed"]
                        stats["skipped"] += result["skipped"]
                        stats["errors"] += result["errors"]
                        stats["original_size"] += result["original_size"]
                        stats["output_size"] += result["output_size"]
                        stats["files"].append({
                            "input": str(img_file),
                            "output": str(output_dir / img_file.relative_to(input_dir)),
                            "original_size": result["original_size"],
                            "output_size": result["output_size"],
                        })
                    except Exception as e:
                        logger.error(f"Failed to process {img_file}: {e}")
                        stats["errors"] += 1

                    progress.update(task, advance=1)

        return stats

    def _resize(
        self,
        img: Image.Image,
        width: Optional[int],
        height: Optional[int],
        mode: str,
        background: Tuple[int, int, int],
    ) -> Image.Image:
        """Resize image according to mode."""
        orig_width, orig_height = img.size

        if mode == "fit":
            # Fit within box, preserve aspect ratio
            if width and height:
                img.thumbnail((width, height), Image.Resampling.LANCZOS)
            elif width:
                ratio = width / orig_width
                new_height = int(orig_height * ratio)
                img = img.resize((width, new_height), Image.Resampling.LANCZOS)
            elif height:
                ratio = height / orig_height
                new_width = int(orig_width * ratio)
                img = img.resize((new_width, height), Image.Resampling.LANCZOS)

        elif mode == "fill":
            # Fill box, crop if needed, preserve aspect ratio
            if width and height:
                target_ratio = width / height
                orig_ratio = orig_width / orig_height

                if orig_ratio > target_ratio:
                    # Image is wider - crop sides
                    new_width = int(orig_height * target_ratio)
                    left = (orig_width - new_width) // 2
                    img = img.crop((left, 0, left + new_width, orig_height))
                else:
                    # Image is taller - crop top/bottom
                    new_height = int(orig_width / target_ratio)
                    top = (orig_height - new_height) // 2
                    img = img.crop((0, top, orig_width, top + new_height))

                img = img.resize((width, height), Image.Resampling.LANCZOS)
            elif width:
                ratio = width / orig_width
                img = img.resize((width, int(orig_height * ratio)), Image.Resampling.LANCZOS)
            elif height:
                ratio = height / orig_height
                img = img.resize((int(orig_width * ratio), height), Image.Resampling.LANCZOS)

        elif mode == "stretch":
            # Stretch to exact dimensions (distorts aspect ratio)
            target_width = width or orig_width
            target_height = height or orig_height
            img = img.resize((target_width, target_height), Image.Resampling.LANCZOS)

        elif mode == "thumbnail":
            # Create thumbnail (max dimensions, preserves aspect)
            max_size = (width or orig_width, height or orig_height)
            img.thumbnail(max_size, Image.Resampling.LANCZOS)

        return img

    def _strip_metadata(self, img: Image.Image) -> Image.Image:
        """Strip EXIF and other metadata."""
        # Create new image without metadata
        data = list(img.getdata())
        new_img = Image.new(img.mode, img.size)
        new_img.putdata(data)
        return new_img

    def _get_save_options(
        self,
        format: str,
        quality: int,
        lossless: bool,
        progressive: bool,
        optimize: bool,
    ) -> dict:
        """Get format-specific save options."""
        options = {}

        format = format.upper()

        if format in ("JPEG", "JPG"):
            options["quality"] = quality
            options["optimize"] = optimize
            options["progressive"] = progressive

        elif format == "PNG":
            options["optimize"] = optimize
            options["compress_level"] = 9 if optimize else 6

        elif format == "WEBP":
            options["quality"] = quality
            options["lossless"] = lossless
            options["method"] = 6 if optimize else 4

        elif format == "AVIF":
            if not HAS_AVIF:
                raise ValueError("AVIF support requires: pip install pillow-avif-plugin")
            options["quality"] = quality
            options["lossless"] = lossless

        elif format in ("HEIF", "HEIC"):
            if not HAS_HEIF:
                raise ValueError("HEIF support requires: pip install pillow-heif")
            options["quality"] = quality

        return options

    # ========== Responsive Images ==========

    def generate_responsive(
        self,
        input_path: str,
        output_dir: str,
        widths: List[int] = None,
        format: str = "webp",
        quality: int = 80,
    ) -> dict:
        """Generate responsive image set (srcset)."""
        if widths is None:
            widths = [320, 640, 768, 1024, 1280, 1920]

        input_path = Path(input_path)
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        stats = {"generated": 0, "srcset": []}

        with Image.open(input_path) as img:
            for width in widths:
                if width >= img.width:
                    continue

                # Calculate height preserving aspect ratio
                height = int(img.height * (width / img.width))

                out_file = output_dir / f"{input_path.stem}-{width}w.{format}"
                self._process_single(
                    input_path, out_file, width, height, "fit", format, quality,
                    False, True, True, True, (255, 255, 255), ""
                )

                stats["generated"] += 1
                stats["srcset"].append(f"{out_file.name} {width}w")

        # Generate HTML srcset string
        stats["srcset_string"] = ", ".join(stats["srcset"])
        return stats


async def main():
    parser = argparse.ArgumentParser(description="Image Optimizer - Batch resize, convert, compress")
    parser.add_argument("input", help="Input file or directory")
    parser.add_argument("output", help="Output file or directory")
    parser.add_argument("--width", type=int, help="Target width")
    parser.add_argument("--height", type=int, help="Target height")
    parser.add_argument("--mode", choices=["fit", "fill", "stretch", "thumbnail"], default="fit")
    parser.add_argument("--format", choices=["jpeg", "png", "webp", "avif", "heif"], help="Output format")
    parser.add_argument("--quality", type=int, default=85, help="Quality 1-100")
    parser.add_argument("--lossless", action="store_true", help="Lossless compression (WebP/AVIF)")
    parser.add_argument("--no-progressive", dest="progressive", action="store_false", help="Disable progressive JPEG")
    parser.add_argument("--keep-metadata", dest="strip_metadata", action="store_false", help="Keep EXIF metadata")
    parser.add_argument("--no-optimize", dest="optimize", action="store_false", help="Disable optimization")
    parser.add_argument("--suffix", default="", help="Suffix for output filenames")
    parser.add_argument("--preserve-structure", action="store_true", help="Preserve directory structure")
    parser.add_argument("--workers", type=int, default=4, help="Parallel workers")
    parser.add_argument("--responsive", action="store_true", help="Generate responsive image set")
    parser.add_argument("--responsive-widths", help="Comma-separated widths for responsive")

    args = parser.parse_args()

    optimizer = ImageOptimizer(max_workers=args.workers)

    if args.responsive:
        widths = [int(w) for w in args.responsive_widths.split(",")] if args.responsive_widths else None
        stats = optimizer.generate_responsive(args.input, args.output, widths, args.format or "webp", args.quality)
        console.print(f"[green]Generated {stats['generated']} responsive images[/green]")
        console.print(f"srcset: {stats['srcset_string']}")
    else:
        stats = optimizer.process(
            args.input, args.output,
            args.width, args.height, args.mode, args.format, args.quality,
            args.lossless, args.progressive, args.strip_metadata, args.optimize,
            (255, 255, 255), args.suffix, args.preserve_structure
        )

        console.print(f"[green]Processed: {stats['processed']}, Skipped: {stats['skipped']}, Errors: {stats['errors']}[/green]")
        if stats['original_size'] > 0:
            reduction = (1 - stats['output_size'] / stats['original_size']) * 100
            console.print(f"Size: {stats['original_size']/1024/1024:.2f}MB -> {stats['output_size']/1024/1024:.2f}MB ({reduction:.1f}% reduction)")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())