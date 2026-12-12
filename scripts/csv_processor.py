#!/usr/bin/env python3
"""
CSV Processor - Merge, split, clean, transform large CSV files efficiently.
Handles files larger than memory using chunked processing.
"""

import argparse
import csv
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable, Iterator
from dataclasses import dataclass

import pandas as pd
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.table import Table

console = Console()
logger = logging.getLogger(__name__)


@dataclass
class CSVStats:
    """Statistics about a CSV file."""
    rows: int
    columns: int
    column_names: List[str]
    dtypes: Dict[str, str]
    memory_usage_mb: float
    null_counts: Dict[str, int]
    sample_rows: List[Dict[str, Any]]


class CSVProcessor:
    """
    Memory-efficient CSV processor with:
    - Chunked reading/writing for large files
    - Data cleaning (deduplication, null handling, type conversion)
    - Merging multiple CSVs
    - Splitting by column values or row count
    - Column operations (rename, reorder, drop, transform)
    - Export to multiple formats
    """

    def __init__(self, chunk_size: int = 10000):
        self.chunk_size = chunk_size

    def analyze(self, filepath: str, sample_size: int = 5) -> CSVStats:
        """Analyze CSV structure without loading entire file."""
        # Read sample for structure
        sample_df = pd.read_csv(filepath, nrows=sample_size)
        column_names = list(sample_df.columns)
        dtypes = {col: str(dtype) for col, dtype in sample_df.dtypes.items()}

        # Count total rows efficiently
        with open(filepath, "r") as f:
            total_rows = sum(1 for _ in f) - 1  # Subtract header

        # Get null counts from sample (approximate)
        null_counts = sample_df.isnull().sum().to_dict()

        # Memory estimate
        memory_usage = sample_df.memory_usage(deep=True).sum() / 1024 / 1024
        estimated_memory = memory_usage * (total_rows / sample_size) if sample_size > 0 else 0

        return CSVStats(
            rows=total_rows,
            columns=len(column_names),
            column_names=column_names,
            dtypes=dtypes,
            memory_usage_mb=round(estimated_memory, 2),
            null_counts=null_counts,
            sample_rows=sample_df.head(sample_size).to_dict("records"),
        )

    def clean(
        self,
        input_path: str,
        output_path: str,
        drop_duplicates: bool = True,
        duplicate_subset: Optional[List[str]] = None,
        drop_null_columns: bool = False,
        drop_null_rows: bool = False,
        null_threshold: float = 0.5,  # Drop columns with >50% nulls
        fill_nulls: Optional[Dict[str, Any]] = None,
        type_conversions: Optional[Dict[str, str]] = None,
        column_renames: Optional[Dict[str, str]] = None,
        drop_columns: Optional[List[str]] = None,
        keep_columns: Optional[List[str]] = None,
        filters: Optional[Dict[str, Any]] = None,  # {"column": "value"} for exact match
        custom_transform: Optional[Callable[[pd.DataFrame], pd.DataFrame]] = None,
    ) -> Dict[str, Any]:
        """
        Clean and transform CSV with chunked processing.

        Returns statistics about the cleaning operation.
        """
        stats = {
            "input_rows": 0,
            "output_rows": 0,
            "dropped_duplicates": 0,
            "dropped_null_rows": 0,
            "dropped_null_columns": 0,
            "filled_nulls": 0,
            "converted_types": 0,
        }

        first_chunk = True
        total_chunks = 0

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task("Processing CSV...", total=None)

            for chunk in pd.read_csv(input_path, chunksize=self.chunk_size):
                total_chunks += 1
                stats["input_rows"] += len(chunk)
                progress.update(task, description=f"Processing chunk {total_chunks} ({len(chunk)} rows)")

                # Drop specified columns
                if drop_columns:
                    chunk = chunk.drop(columns=[c for c in drop_columns if c in chunk.columns], errors="ignore")

                # Keep only specified columns
                if keep_columns:
                    chunk = chunk[[c for c in keep_columns if c in chunk.columns]]

                # Rename columns
                if column_renames:
                    chunk = chunk.rename(columns=column_renames)

                # Type conversions
                if type_conversions:
                    for col, dtype in type_conversions.items():
                        if col in chunk.columns:
                            try:
                                if dtype == "datetime":
                                    chunk[col] = pd.to_datetime(chunk[col], errors="coerce")
                                elif dtype == "numeric":
                                    chunk[col] = pd.to_numeric(chunk[col], errors="coerce")
                                elif dtype == "category":
                                    chunk[col] = chunk[col].astype("category")
                                else:
                                    chunk[col] = chunk[col].astype(dtype)
                                stats["converted_types"] += 1
                            except Exception as e:
                                logger.warning(f"Failed to convert {col} to {dtype}: {e}")

                # Fill nulls
                if fill_nulls:
                    for col, value in fill_nulls.items():
                        if col in chunk.columns:
                            null_count = chunk[col].isnull().sum()
                            chunk[col] = chunk[col].fillna(value)
                            stats["filled_nulls"] += null_count

                # Drop rows with any nulls
                if drop_null_rows:
                    before = len(chunk)
                    chunk = chunk.dropna()
                    stats["dropped_null_rows"] += before - len(chunk)

                # Drop columns with high null percentage
                if drop_null_columns:
                    null_ratios = chunk.isnull().mean()
                    cols_to_drop = null_ratios[null_ratios > null_threshold].index.tolist()
                    if cols_to_drop:
                        chunk = chunk.drop(columns=cols_to_drop)
                        stats["dropped_null_columns"] += len(cols_to_drop)

                # Apply filters
                if filters:
                    for col, value in filters.items():
                        if col in chunk.columns:
                            chunk = chunk[chunk[col] == value]

                # Custom transform
                if custom_transform:
                    chunk = custom_transform(chunk)

                # Drop duplicates
                if drop_duplicates:
                    before = len(chunk)
                    if duplicate_subset:
                        chunk = chunk.drop_duplicates(subset=duplicate_subset, keep="first")
                    else:
                        chunk = chunk.drop_duplicates(keep="first")
                    stats["dropped_duplicates"] += before - len(chunk)

                # Write chunk
                mode = "w" if first_chunk else "a"
                header = first_chunk
                chunk.to_csv(output_path, mode=mode, header=header, index=False)
                stats["output_rows"] += len(chunk)
                first_chunk = False

        return stats

    def merge(
        self,
        input_paths: List[str],
        output_path: str,
        on: Optional[str] = None,
        how: str = "outer",
        dedupe: bool = True,
    ) -> Dict[str, Any]:
        """
        Merge multiple CSV files.

        Args:
            input_paths: List of CSV file paths
            output_path: Output file path
            on: Column to join on (if None, concatenates vertically)
            how: Join type (inner, outer, left, right)
            dedupe: Remove duplicate rows after merge
        """
        stats = {"files_merged": len(input_paths), "total_input_rows": 0, "output_rows": 0}

        if on is None:
            # Vertical concatenation
            first = True
            for path in input_paths:
                for chunk in pd.read_csv(path, chunksize=self.chunk_size):
                    stats["total_input_rows"] += len(chunk)
                    mode = "w" if first else "a"
                    header = first
                    chunk.to_csv(output_path, mode=mode, header=header, index=False)
                    stats["output_rows"] += len(chunk)
                    first = False
        else:
            # Join on column - load first file fully (assuming it fits in memory)
            # For very large files, use chunked merge approach
            base_df = pd.read_csv(input_paths[0])
            stats["total_input_rows"] += len(base_df)

            for path in input_paths[1:]:
                other_df = pd.read_csv(path)
                stats["total_input_rows"] += len(other_df)
                base_df = base_df.merge(other_df, on=on, how=how)

            if dedupe:
                base_df = base_df.drop_duplicates()

            base_df.to_csv(output_path, index=False)
            stats["output_rows"] = len(base_df)

        return stats

    def split(
        self,
        input_path: str,
        output_dir: str,
        by_column: Optional[str] = None,
        rows_per_file: Optional[int] = None,
        prefix: str = "split_",
    ) -> Dict[str, Any]:
        """
        Split CSV into multiple files.

        Args:
            input_path: Input CSV file
            output_dir: Output directory
            by_column: Split by unique values in this column
            rows_per_file: Split by row count (alternative to by_column)
            prefix: Output file prefix
        """
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        stats = {"files_created": 0, "total_rows": 0}

        if by_column:
            # Split by column values
            for chunk in pd.read_csv(input_path, chunksize=self.chunk_size):
                stats["total_rows"] += len(chunk)
                for value, group in chunk.groupby(by_column):
                    safe_value = str(value).replace("/", "_").replace("\\", "_")[:50]
                    filename = output_path / f"{prefix}{by_column}_{safe_value}.csv"
                    mode = "a" if filename.exists() else "w"
                    header = not filename.exists()
                    group.to_csv(filename, mode=mode, header=header, index=False)
                    stats["files_created"] += 1 if not filename.exists() else 0
        elif rows_per_file:
            # Split by row count
            file_num = 0
            buffer = []
            for chunk in pd.read_csv(input_path, chunksize=self.chunk_size):
                for _, row in chunk.iterrows():
                    buffer.append(row)
                    if len(buffer) >= rows_per_file:
                        df = pd.DataFrame(buffer)
                        filename = output_path / f"{prefix}{file_num:04d}.csv"
                        df.to_csv(filename, index=False)
                        stats["files_created"] += 1
                        stats["total_rows"] += len(df)
                        buffer = []
                        file_num += 1

            # Write remaining
            if buffer:
                df = pd.DataFrame(buffer)
                filename = output_path / f"{prefix}{file_num:04d}.csv"
                df.to_csv(filename, index=False)
                stats["files_created"] += 1
                stats["total_rows"] += len(df)
        else:
            raise ValueError("Either by_column or rows_per_file must be specified")

        return stats

    def export(
        self,
        input_path: str,
        output_path: str,
        format: str = "json",
        orient: str = "records",
    ) -> Dict[str, Any]:
        """Export CSV to other formats."""
        stats = {"input_rows": 0, "output_path": output_path}

        if format == "json":
            first = True
            with open(output_path, "w") as f:
                f.write("[\n")
                for chunk in pd.read_csv(input_path, chunksize=self.chunk_size):
                    stats["input_rows"] += len(chunk)
                    json_str = chunk.to_json(orient=orient, force_ascii=False)
                    if not first:
                        f.write(",\n")
                    f.write(json_str[1:-1])  # Remove outer brackets
                    first = False
                f.write("\n]")
        elif format == "jsonl":
            with open(output_path, "w") as f:
                for chunk in pd.read_csv(input_path, chunksize=self.chunk_size):
                    stats["input_rows"] += len(chunk)
                    for _, row in chunk.iterrows():
                        f.write(row.to_json(force_ascii=False) + "\n")
        elif format == "parquet":
            # Read all for parquet (columnar format benefits from full data)
            df = pd.read_csv(input_path)
            stats["input_rows"] = len(df)
            df.to_parquet(output_path, index=False)
        elif format == "excel":
            df = pd.read_csv(input_path)
            stats["input_rows"] = len(df)
            df.to_excel(output_path, index=False)
        else:
            raise ValueError(f"Unsupported format: {format}")

        return stats


def print_stats(stats: CSVStats):
    """Pretty print CSV statistics."""
    table = Table(title="CSV Analysis")
    table.add_column("Property", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Rows", f"{stats.rows:,}")
    table.add_row("Columns", str(stats.columns))
    table.add_row("Est. Memory", f"{stats.memory_usage_mb:.2f} MB")
    table.add_row("Columns", ", ".join(stats.column_names[:10]) + ("..." if len(stats.column_names) > 10 else ""))

    console.print(table)

    # Null counts
    if any(stats.null_counts.values()):
        null_table = Table(title="Null Counts (sample)")
        null_table.add_column("Column", style="cyan")
        null_table.add_column("Nulls", style="red")
        for col, count in stats.null_counts.items():
            if count > 0:
                null_table.add_row(col, str(count))
        console.print(null_table)


async def main():
    parser = argparse.ArgumentParser(description="CSV Processor - Clean, merge, split, transform CSV files")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Analyze command
    analyze_parser = subparsers.add_parser("analyze", help="Analyze CSV structure")
    analyze_parser.add_argument("input", help="Input CSV file")

    # Clean command
    clean_parser = subparsers.add_parser("clean", help="Clean and transform CSV")
    clean_parser.add_argument("input", help="Input CSV file")
    clean_parser.add_argument("output", help="Output CSV file")
    clean_parser.add_argument("--drop-duplicates", action="store_true", default=True)
    clean_parser.add_argument("--no-drop-duplicates", dest="drop_duplicates", action="store_false")
    clean_parser.add_argument("--duplicate-subset", nargs="+", help="Columns to check for duplicates")
    clean_parser.add_argument("--drop-null-rows", action="store_true")
    clean_parser.add_argument("--drop-null-columns", action="store_true")
    clean_parser.add_argument("--null-threshold", type=float, default=0.5)
    clean_parser.add_argument("--fill-nulls", help="JSON string: {'col': 'value'}")
    clean_parser.add_argument("--type-conversions", help="JSON string: {'col': 'dtype'}")
    clean_parser.add_argument("--rename-columns", help="JSON string: {'old': 'new'}")
    clean_parser.add_argument("--drop-columns", nargs="+", help="Columns to drop")
    clean_parser.add_argument("--keep-columns", nargs="+", help="Columns to keep")
    clean_parser.add_argument("--filters", help="JSON string: {'col': 'value'}")

    # Merge command
    merge_parser = subparsers.add_parser("merge", help="Merge multiple CSV files")
    merge_parser.add_argument("inputs", nargs="+", help="Input CSV files")
    merge_parser.add_argument("output", help="Output CSV file")
    merge_parser.add_argument("--on", help="Column to join on")
    merge_parser.add_argument("--how", choices=["inner", "outer", "left", "right"], default="outer")

    # Split command
    split_parser = subparsers.add_parser("split", help="Split CSV into multiple files")
    split_parser.add_argument("input", help="Input CSV file")
    split_parser.add_argument("output_dir", help="Output directory")
    split_parser.add_argument("--by-column", help="Split by column values")
    split_parser.add_argument("--rows-per-file", type=int, help="Split by row count")
    split_parser.add_argument("--prefix", default="split_", help="Output file prefix")

    # Export command
    export_parser = subparsers.add_parser("export", help="Export CSV to other formats")
    export_parser.add_argument("input", help="Input CSV file")
    export_parser.add_argument("output", help="Output file")
    export_parser.add_argument("--format", choices=["json", "jsonl", "parquet", "excel"], default="json")

    args = parser.parse_args()

    processor = CSVProcessor()

    if args.command == "analyze":
        stats = processor.analyze(args.input)
        print_stats(stats)

    elif args.command == "clean":
        fill_nulls = json.loads(args.fill_nulls) if args.fill_nulls else None
        type_conversions = json.loads(args.type_conversions) if args.type_conversions else None
        column_renames = json.loads(args.rename_columns) if args.rename_columns else None
        filters = json.loads(args.filters) if args.filters else None

        stats = processor.clean(
            input_path=args.input,
            output_path=args.output,
            drop_duplicates=args.drop_duplicates,
            duplicate_subset=args.duplicate_subset,
            drop_null_rows=args.drop_null_rows,
            drop_null_columns=args.drop_null_columns,
            null_threshold=args.null_threshold,
            fill_nulls=fill_nulls,
            type_conversions=type_conversions,
            column_renames=column_renames,
            drop_columns=args.drop_columns,
            keep_columns=args.keep_columns,
            filters=filters,
        )

        console.print("[green]Cleaning complete![/green]")
        for key, value in stats.items():
            console.print(f"  {key}: {value}")

    elif args.command == "merge":
        stats = processor.merge(args.inputs, args.output, on=args.on, how=args.how)
        console.print("[green]Merge complete![/green]")
        for key, value in stats.items():
            console.print(f"  {key}: {value}")

    elif args.command == "split":
        stats = processor.split(
            args.input,
            args.output_dir,
            by_column=args.by_column,
            rows_per_file=args.rows_per_file,
            prefix=args.prefix,
        )
        console.print("[green]Split complete![/green]")
        for key, value in stats.items():
            console.print(f"  {key}: {value}")

    elif args.command == "export":
        stats = processor.export(args.input, args.output, format=args.format)
        console.print("[green]Export complete![/green]")
        for key, value in stats.items():
            console.print(f"  {key}: {value}")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())