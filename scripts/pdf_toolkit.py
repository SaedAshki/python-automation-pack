#!/usr/bin/env python3
"""
PDF Toolkit - Merge, split, extract text, OCR, watermark, and more.
Production-ready PDF manipulation for document automation.
"""

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

console = Console()
logger = logging.getLogger(__name__)

# Check for optional dependencies
try:
    import pypdf
    HAS_PYPDF = True
except ImportError:
    HAS_PYPDF = False

try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False

try:
    from PIL import Image
    import pytesseract
    HAS_OCR = True
except ImportError:
    HAS_OCR = False


class PDFToolkit:
    """
    Comprehensive PDF toolkit with:
    - Merge multiple PDFs
    - Split PDF by pages or ranges
    - Extract text (with pdfplumber for better accuracy)
    - Extract images
    - OCR scanned PDFs
    - Add watermarks (text or image)
    - Rotate pages
    - Compress/optimize
    - Add/remove password protection
    - Extract metadata
    - Convert to images
    """

    def __init__(self):
        if not HAS_PYPDF:
            raise ImportError("pypdf is required. Install with: pip install pypdf")
        if not HAS_PDFPLUMBER:
            console.print("[yellow]pdfplumber not installed. Text extraction will be limited.[/yellow]")

    # ========== Merge & Split ==========

    def merge(self, input_paths: List[str], output_path: str) -> dict:
        """Merge multiple PDFs into one."""
        merger = pypdf.PdfMerger()
        stats = {"files_merged": 0, "total_pages": 0}

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Merging PDFs...", total=len(input_paths))

            for path in input_paths:
                try:
                    reader = pypdf.PdfReader(path)
                    merger.append(reader)
                    stats["files_merged"] += 1
                    stats["total_pages"] += len(reader.pages)
                    progress.update(task, advance=1, description=f"Merged {Path(path).name}")
                except Exception as e:
                    logger.error(f"Failed to merge {path}: {e}")

        merger.write(output_path)
        merger.close()
        return stats

    def split(
        self,
        input_path: str,
        output_dir: str,
        pages_per_file: int = 1,
        page_ranges: Optional[List[Tuple[int, int]]] = None,
    ) -> dict:
        """
        Split PDF into multiple files.

        Args:
            input_path: Source PDF
            output_dir: Output directory
            pages_per_file: Pages per output file (if page_ranges not specified)
            page_ranges: List of (start, end) page ranges (1-indexed, inclusive)
        """
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        reader = pypdf.PdfReader(input_path)
        total_pages = len(reader.pages)
        stats = {"files_created": 0, "total_pages": total_pages}

        if page_ranges:
            # Split by specific ranges
            for i, (start, end) in enumerate(page_ranges):
                start = max(1, start) - 1  # Convert to 0-indexed
                end = min(total_pages, end)
                writer = pypdf.PdfWriter()
                for page_num in range(start, end):
                    writer.add_page(reader.pages[page_num])

                output_path = Path(output_dir) / f"split_{i+1:03d}_pages_{start+1}-{end}.pdf"
                with open(output_path, "wb") as f:
                    writer.write(f)
                stats["files_created"] += 1
        else:
            # Split by pages per file
            for i in range(0, total_pages, pages_per_file):
                writer = pypdf.PdfWriter()
                end = min(i + pages_per_file, total_pages)
                for page_num in range(i, end):
                    writer.add_page(reader.pages[page_num])

                output_path = Path(output_dir) / f"split_{i//pages_per_file + 1:03d}_pages_{i+1}-{end}.pdf"
                with open(output_path, "wb") as f:
                    writer.write(f)
                stats["files_created"] += 1

        return stats

    # ========== Text Extraction ==========

    def extract_text(
        self,
        input_path: str,
        output_path: Optional[str] = None,
        pages: Optional[List[int]] = None,
        layout: bool = True,
    ) -> str:
        """Extract text from PDF using pdfplumber (better layout preservation)."""
        if not HAS_PDFPLUMBER:
            return self._extract_text_pypdf(input_path, pages)

        full_text = []
        with pdfplumber.open(input_path) as pdf:
            page_indices = pages if pages else range(len(pdf.pages))

            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                TaskProgressColumn(),
                console=console,
            ) as progress:
                task = progress.add_task("Extracting text...", total=len(page_indices))

                for page_num in page_indices:
                    page = pdf.pages[page_num]
                    if layout:
                        text = page.extract_text(layout=True) or ""
                    else:
                        text = page.extract_text() or ""
                    full_text.append(f"--- Page {page_num + 1} ---\n{text}")
                    progress.update(task, advance=1)

        result = "\n\n".join(full_text)

        if output_path:
            Path(output_path).write_text(result, encoding="utf-8")
            console.print(f"[green]Text saved to {output_path}[/green]")

        return result

    def _extract_text_pypdf(self, input_path: str, pages: Optional[List[int]] = None) -> str:
        """Fallback text extraction using pypdf."""
        reader = pypdf.PdfReader(input_path)
        page_indices = pages if pages else range(len(reader.pages))
        full_text = []

        for page_num in page_indices:
            text = reader.pages[page_num].extract_text() or ""
            full_text.append(f"--- Page {page_num + 1} ---\n{text}")

        return "\n\n".join(full_text)

    def extract_tables(self, input_path: str, output_dir: str) -> dict:
        """Extract tables from PDF to CSV files."""
        if not HAS_PDFPLUMBER:
            raise ImportError("pdfplumber required for table extraction")

        Path(output_dir).mkdir(parents=True, exist_ok=True)
        stats = {"tables_found": 0, "files_created": 0}

        with pdfplumber.open(input_path) as pdf:
            for page_num, page in enumerate(pdf.pages):
                tables = page.extract_tables()
                for table_idx, table in enumerate(tables):
                    if table and len(table) > 1:  # Has header + data
                        import csv
                        filename = Path(output_dir) / f"page_{page_num+1}_table_{table_idx+1}.csv"
                        with open(filename, "w", newline="", encoding="utf-8") as f:
                            writer = csv.writer(f)
                            writer.writerows(table)
                        stats["tables_found"] += 1
                        stats["files_created"] += 1

        return stats

    # ========== Image Extraction ==========

    def extract_images(self, input_path: str, output_dir: str) -> dict:
        """Extract images from PDF."""
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        reader = pypdf.PdfReader(input_path)
        stats = {"images_extracted": 0}

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Extracting images...", total=len(reader.pages))

            for page_num, page in enumerate(reader.pages):
                if "/Resources" in page and "/XObject" in page["/Resources"]:
                    xobjects = page["/Resources"]["/XObject"].get_object()
                    for obj_name, obj in xobjects.items():
                        if obj.get("/Subtype") == "/Image":
                            try:
                                data = obj.get_data()
                                ext = self._get_image_extension(obj)
                                filename = Path(output_dir) / f"page_{page_num+1}_{obj_name[1:]}{ext}"
                                with open(filename, "wb") as f:
                                    f.write(data)
                                stats["images_extracted"] += 1
                            except Exception as e:
                                logger.warning(f"Failed to extract image {obj_name}: {e}")
                progress.update(task, advance=1)

        return stats

    def _get_image_extension(self, obj) -> str:
        """Determine image file extension from PDF object."""
        filter_type = obj.get("/Filter")
        if filter_type == "/DCTDecode":
            return ".jpg"
        elif filter_type == "/FlateDecode":
            return ".png"
        elif filter_type == "/JPXDecode":
            return ".jp2"
        elif filter_type == "/CCITTFaxDecode":
            return ".tiff"
        return ".bin"

    # ========== OCR ==========

    def ocr(
        self,
        input_path: str,
        output_path: str,
        language: str = "eng",
        dpi: int = 300,
    ) -> dict:
        """OCR a scanned PDF and create searchable PDF."""
        if not HAS_OCR:
            raise ImportError("OCR requires: pip install pillow pytesseract pdf2image")

        from pdf2image import convert_from_path

        stats = {"pages_processed": 0, "text_length": 0}

        # Convert PDF to images
        images = convert_from_path(input_path, dpi=dpi)

        writer = pypdf.PdfWriter()

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("OCR processing...", total=len(images))

            for i, image in enumerate(images):
                # Run OCR
                text = pytesseract.image_to_string(image, lang=language)
                stats["text_length"] += len(text)

                # Create PDF page with OCR text (invisible text layer)
                # Note: This is simplified. For production, use pdfplumber + OCR overlay
                pdf_bytes = pytesseract.image_to_pdf_or_hocr(image, lang=language, extension="pdf")
                reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
                writer.add_page(reader.pages[0])

                stats["pages_processed"] += 1
                progress.update(task, advance=1)

        with open(output_path, "wb") as f:
            writer.write(f)

        return stats

    # ========== Watermarking ==========

    def add_text_watermark(
        self,
        input_path: str,
        output_path: str,
        text: str,
        font_size: int = 50,
        opacity: float = 0.3,
        rotation: int = 45,
        color: Tuple[float, float, float] = (0.5, 0.5, 0.5),
        pages: Optional[List[int]] = None,
    ) -> dict:
        """Add text watermark to PDF pages."""
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas
        import io

        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()
        stats = {"pages_watermarked": 0}

        # Create watermark page
        packet = io.BytesIO()
        c = canvas.Canvas(packet, pagesize=letter)
        c.setFont("Helvetica", font_size)
        c.setFillColorRGB(*color, alpha=opacity)
        c.saveState()
        c.translate(300, 400)  # Center
        c.rotate(rotation)
        c.drawCentredString(0, 0, text)
        c.restoreState()
        c.save()

        packet.seek(0)
        watermark = pypdf.PdfReader(packet)
        watermark_page = watermark.pages[0]

        page_indices = pages if pages else range(len(reader.pages))

        for page_num in page_indices:
            page = reader.pages[page_num]
            page.merge_page(watermark_page)
            writer.add_page(page)
            stats["pages_watermarked"] += 1

        # Copy remaining pages without watermark
        for page_num in range(len(reader.pages)):
            if page_num not in page_indices:
                writer.add_page(reader.pages[page_num])

        with open(output_path, "wb") as f:
            writer.write(f)

        return stats

    def add_image_watermark(
        self,
        input_path: str,
        output_path: str,
        image_path: str,
        opacity: float = 0.3,
        position: str = "center",  # center, tile, corners
        scale: float = 0.3,
        pages: Optional[List[int]] = None,
    ) -> dict:
        """Add image watermark to PDF pages."""
        from reportlab.lib.pagesizes import letter
        from reportlab.pdfgen import canvas
        import io

        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()
        stats = {"pages_watermarked": 0}

        # Get image dimensions
        img = Image.open(image_path)
        img_width, img_height = img.size
        page_width, page_height = letter

        # Create watermark page
        packet = io.BytesIO()
        c = canvas.Canvas(packet, pagesize=letter)

        if position == "tile":
            # Tile across page
            scaled_w = img_width * scale
            scaled_h = img_height * scale
            for x in range(0, int(page_width), int(scaled_w)):
                for y in range(0, int(page_height), int(scaled_h)):
                    c.saveState()
                    c.setFillAlpha(opacity)
                    c.drawImage(image_path, x, y, width=scaled_w, height=scaled_h, mask='auto')
                    c.restoreState()
        else:
            # Single watermark
            scaled_w = img_width * scale
            scaled_h = img_height * scale

            if position == "center":
                x = (page_width - scaled_w) / 2
                y = (page_height - scaled_h) / 2
            elif position == "corners":
                positions = [
                    (50, 50),  # bottom-left
                    (page_width - scaled_w - 50, 50),  # bottom-right
                    (50, page_height - scaled_h - 50),  # top-left
                    (page_width - scaled_w - 50, page_height - scaled_h - 50),  # top-right
                ]
                for px, py in positions:
                    c.saveState()
                    c.setFillAlpha(opacity)
                    c.drawImage(image_path, px, py, width=scaled_w, height=scaled_h, mask='auto')
                    c.restoreState()
                c.save()
                packet.seek(0)
                watermark = pypdf.PdfReader(packet)
                watermark_page = watermark.pages[0]

                page_indices = pages if pages else range(len(reader.pages))
                for page_num in page_indices:
                    page = reader.pages[page_num]
                    page.merge_page(watermark_page)
                    writer.add_page(page)
                    stats["pages_watermarked"] += 1

                # Copy remaining
                for page_num in range(len(reader.pages)):
                    if page_num not in page_indices:
                        writer.add_page(reader.pages[page_num])

                with open(output_path, "wb") as f:
                    writer.write(f)
                return stats
            else:
                x = (page_width - scaled_w) / 2
                y = (page_height - scaled_h) / 2

            c.saveState()
            c.setFillAlpha(opacity)
            c.drawImage(image_path, x, y, width=scaled_w, height=scaled_h, mask='auto')
            c.restoreState()

        c.save()
        packet.seek(0)
        watermark = pypdf.PdfReader(packet)
        watermark_page = watermark.pages[0]

        page_indices = pages if pages else range(len(reader.pages))
        for page_num in page_indices:
            page = reader.pages[page_num]
            page.merge_page(watermark_page)
            writer.add_page(page)
            stats["pages_watermarked"] += 1

        for page_num in range(len(reader.pages)):
            if page_num not in page_indices:
                writer.add_page(reader.pages[page_num])

        with open(output_path, "wb") as f:
            writer.write(f)

        return stats

    # ========== Rotation ==========

    def rotate_pages(
        self,
        input_path: str,
        output_path: str,
        rotation: int,  # 90, 180, 270
        pages: Optional[List[int]] = None,
    ) -> dict:
        """Rotate specific pages."""
        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()
        stats = {"pages_rotated": 0}

        page_indices = pages if pages else range(len(reader.pages))

        for page_num in range(len(reader.pages)):
            page = reader.pages[page_num]
            if page_num in page_indices:
                page.rotate(rotation)
                stats["pages_rotated"] += 1
            writer.add_page(page)

        with open(output_path, "wb") as f:
            writer.write(f)

        return stats

    # ========== Metadata ==========

    def get_metadata(self, input_path: str) -> dict:
        """Extract PDF metadata."""
        reader = pypdf.PdfReader(input_path)
        meta = reader.metadata or {}

        return {
            "title": meta.get("/Title", ""),
            "author": meta.get("/Author", ""),
            "subject": meta.get("/Subject", ""),
            "creator": meta.get("/Creator", ""),
            "producer": meta.get("/Producer", ""),
            "creation_date": str(meta.get("/CreationDate", "")),
            "modification_date": str(meta.get("/ModDate", "")),
            "pages": len(reader.pages),
            "page_size": self._get_page_size(reader.pages[0]) if reader.pages else None,
        }

    def _get_page_size(self, page) -> dict:
        """Get page dimensions in points."""
        mediabox = page.mediabox
        return {
            "width": float(mediabox.width),
            "height": float(mediabox.height),
        }

    def set_metadata(self, input_path: str, output_path: str, metadata: dict) -> dict:
        """Set PDF metadata."""
        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()

        for page in reader.pages:
            writer.add_page(page)

        # Add metadata
        meta_dict = {}
        if metadata.get("title"):
            meta_dict["/Title"] = metadata["title"]
        if metadata.get("author"):
            meta_dict["/Author"] = metadata["author"]
        if metadata.get("subject"):
            meta_dict["/Subject"] = metadata["subject"]
        if metadata.get("creator"):
            meta_dict["/Creator"] = metadata["creator"]
        if metadata.get("producer"):
            meta_dict["/Producer"] = metadata["producer"]

        writer.add_metadata(meta_dict)

        with open(output_path, "wb") as f:
            writer.write(f)

        return {"updated": True}

    # ========== Password Protection ==========

    def encrypt(
        self,
        input_path: str,
        output_path: str,
        user_password: str,
        owner_password: Optional[str] = None,
        permissions: Optional[dict] = None,
    ) -> dict:
        """Add password protection to PDF."""
        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()

        for page in reader.pages:
            writer.add_page(page)

        owner_pwd = owner_password or user_password
        writer.encrypt(
            user_password=user_password,
            owner_password=owner_pwd,
            permissions=permissions or {},
        )

        with open(output_path, "wb") as f:
            writer.write(f)

        return {"encrypted": True}

    def decrypt(self, input_path: str, output_path: str, password: str) -> dict:
        """Remove password protection from PDF."""
        reader = pypdf.PdfReader(input_path)

        if reader.is_encrypted:
            if not reader.decrypt(password):
                raise ValueError("Incorrect password")

        writer = pypdf.PdfWriter()
        for page in reader.pages:
            writer.add_page(page)

        with open(output_path, "wb") as f:
            writer.write(f)

        return {"decrypted": True}

    # ========== Compression ==========

    def compress(self, input_path: str, output_path: str, quality: int = 75) -> dict:
        """Compress PDF by downsampling images."""
        # Note: True compression requires Ghostscript or similar
        # This is a basic implementation using pypdf
        reader = pypdf.PdfReader(input_path)
        writer = pypdf.PdfWriter()

        original_size = Path(input_path).stat().st_size

        for page in reader.pages:
            writer.add_page(page)

        # Add compression
        writer.compress_identical_objects()

        with open(output_path, "wb") as f:
            writer.write(f)

        compressed_size = Path(output_path).stat().st_size

        return {
            "original_size_mb": round(original_size / 1024 / 1024, 2),
            "compressed_size_mb": round(compressed_size / 1024 / 1024, 2),
            "reduction_percent": round((1 - compressed_size / original_size) * 100, 1),
        }


async def main():
    parser = argparse.ArgumentParser(description="PDF Toolkit - Merge, split, extract, OCR, watermark, and more")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Merge
    merge_p = subparsers.add_parser("merge", help="Merge multiple PDFs")
    merge_p.add_argument("inputs", nargs="+", help="Input PDF files")
    merge_p.add_argument("output", help="Output PDF file")

    # Split
    split_p = subparsers.add_parser("split", help="Split PDF")
    split_p.add_argument("input", help="Input PDF file")
    split_p.add_argument("output_dir", help="Output directory")
    split_p.add_argument("--pages-per-file", type=int, default=1)
    split_p.add_argument("--ranges", help="Page ranges as start-end,start-end (e.g., 1-5,6-10)")

    # Extract text
    text_p = subparsers.add_parser("extract-text", help="Extract text from PDF")
    text_p.add_argument("input", help="Input PDF file")
    text_p.add_argument("-o", "--output", help="Output text file")
    text_p.add_argument("--pages", help="Page numbers (1-indexed, comma-separated)")

    # Extract tables
    tables_p = subparsers.add_parser("extract-tables", help="Extract tables to CSV")
    tables_p.add_argument("input", help="Input PDF file")
    tables_p.add_argument("output_dir", help="Output directory")

    # Extract images
    images_p = subparsers.add_parser("extract-images", help="Extract images from PDF")
    images_p.add_argument("input", help="Input PDF file")
    images_p.add_argument("output_dir", help="Output directory")

    # OCR
    ocr_p = subparsers.add_parser("ocr", help="OCR scanned PDF")
    ocr_p.add_argument("input", help="Input PDF file")
    ocr_p.add_argument("output", help="Output searchable PDF")
    ocr_p.add_argument("--lang", default="eng", help="OCR language")
    ocr_p.add_argument("--dpi", type=int, default=300)

    # Watermark text
    wt_p = subparsers.add_parser("watermark-text", help="Add text watermark")
    wt_p.add_argument("input", help="Input PDF file")
    wt_p.add_argument("output", help="Output PDF file")
    wt_p.add_argument("text", help="Watermark text")
    wt_p.add_argument("--font-size", type=int, default=50)
    wt_p.add_argument("--opacity", type=float, default=0.3)
    wt_p.add_argument("--rotation", type=int, default=45)

    # Watermark image
    wi_p = subparsers.add_parser("watermark-image", help="Add image watermark")
    wi_p.add_argument("input", help="Input PDF file")
    wi_p.add_argument("output", help="Output PDF file")
    wi_p.add_argument("image", help="Watermark image file")
    wi_p.add_argument("--opacity", type=float, default=0.3)
    wi_p.add_argument("--position", choices=["center", "tile", "corners"], default="center")
    wi_p.add_argument("--scale", type=float, default=0.3)

    # Rotate
    rot_p = subparsers.add_parser("rotate", help="Rotate pages")
    rot_p.add_argument("input", help="Input PDF file")
    rot_p.add_argument("output", help="Output PDF file")
    rot_p.add_argument("rotation", type=int, choices=[90, 180, 270])
    rot_p.add_argument("--pages", help="Page numbers (1-indexed, comma-separated)")

    # Metadata
    meta_p = subparsers.add_parser("metadata", help="Get/set PDF metadata")
    meta_p.add_argument("input", help="Input PDF file")
    meta_p.add_argument("--output", help="Output PDF file (for setting)")
    meta_p.add_argument("--title")
    meta_p.add_argument("--author")
    meta_p.add_argument("--subject")

    # Encrypt
    enc_p = subparsers.add_parser("encrypt", help="Add password protection")
    enc_p.add_argument("input", help="Input PDF file")
    enc_p.add_argument("output", help="Output PDF file")
    enc_p.add_argument("password", help="User password")
    enc_p.add_argument("--owner-password", help="Owner password (default: same as user)")

    # Decrypt
    dec_p = subparsers.add_parser("decrypt", help="Remove password protection")
    dec_p.add_argument("input", help="Input PDF file")
    dec_p.add_argument("output", help="Output PDF file")
    dec_p.add_argument("password", help="Password")

    # Compress
    comp_p = subparsers.add_parser("compress", help="Compress PDF")
    comp_p.add_argument("input", help="Input PDF file")
    comp_p.add_argument("output", help="Output PDF file")
    comp_p.add_argument("--quality", type=int, default=75)

    args = parser.parse_args()

    toolkit = PDFToolkit()

    if args.command == "merge":
        stats = toolkit.merge(args.inputs, args.output)
        console.print(f"[green]Merged {stats['files_merged']} files, {stats['total_pages']} pages[/green]")

    elif args.command == "split":
        ranges = None
        if args.ranges:
            ranges = []
            for r in args.ranges.split(","):
                start, end = map(int, r.split("-"))
                ranges.append((start, end))
        stats = toolkit.split(args.input, args.output_dir, args.pages_per_file, ranges)
        console.print(f"[green]Created {stats['files_created']} files[/green]")

    elif args.command == "extract-text":
        pages = [int(p) - 1 for p in args.pages.split(",")] if args.pages else None
        toolkit.extract_text(args.input, args.output, pages)

    elif args.command == "extract-tables":
        stats = toolkit.extract_tables(args.input, args.output_dir)
        console.print(f"[green]Extracted {stats['tables_found']} tables to {stats['files_created']} CSV files[/green]")

    elif args.command == "extract-images":
        stats = toolkit.extract_images(args.input, args.output_dir)
        console.print(f"[green]Extracted {stats['images_extracted']} images[/green]")

    elif args.command == "ocr":
        stats = toolkit.ocr(args.input, args.output, args.lang, args.dpi)
        console.print(f"[green]OCR complete: {stats['pages_processed']} pages, {stats['text_length']} chars[/green]")

    elif args.command == "watermark-text":
        stats = toolkit.add_text_watermark(
            args.input, args.output, args.text,
            args.font_size, args.opacity, args.rotation
        )
        console.print(f"[green]Watermarked {stats['pages_watermarked']} pages[/green]")

    elif args.command == "watermark-image":
        stats = toolkit.add_image_watermark(
            args.input, args.output, args.image,
            args.opacity, args.position, args.scale
        )
        console.print(f"[green]Watermarked {stats['pages_watermarked']} pages[/green]")

    elif args.command == "rotate":
        pages = [int(p) - 1 for p in args.pages.split(",")] if args.pages else None
        stats = toolkit.rotate_pages(args.input, args.output, args.rotation, pages)
        console.print(f"[green]Rotated {stats['pages_rotated']} pages[/green]")

    elif args.command == "metadata":
        if args.output:
            metadata = {k: v for k, v in vars(args).items() if k in ["title", "author", "subject"] and v}
            toolkit.set_metadata(args.input, args.output, metadata)
            console.print("[green]Metadata updated[/green]")
        else:
            meta = toolkit.get_metadata(args.input)
            for k, v in meta.items():
                console.print(f"  {k}: {v}")

    elif args.command == "encrypt":
        toolkit.encrypt(args.input, args.output, args.password, args.owner_password)
        console.print("[green]PDF encrypted[/green]")

    elif args.command == "decrypt":
        toolkit.decrypt(args.input, args.output, args.password)
        console.print("[green]PDF decrypted[/green]")

    elif args.command == "compress":
        stats = toolkit.compress(args.input, args.output, args.quality)
        console.print(f"[green]Compressed: {stats['original_size_mb']}MB -> {stats['compressed_size_mb']}MB ({stats['reduction_percent']}% reduction)[/green]")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())