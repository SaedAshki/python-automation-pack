#!/usr/bin/env python3
"""
Robust Web Scraper with retry, rate-limiting, proxy support, and multiple export formats.
"""

import asyncio
import csv
import json
import logging
import random
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Callable
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

console = Console()
logger = logging.getLogger(__name__)


@dataclass
class ScrapedItem:
    """Represents a single scraped data item."""
    url: str
    data: Dict[str, Any]
    timestamp: float
    status_code: int


@dataclass
class ScraperConfig:
    """Configuration for the web scraper."""
    rate_limit: float = 1.0          # requests per second
    max_retries: int = 3
    timeout: float = 30.0
    use_proxy: bool = False
    proxy_list: List[str] = None
    user_agents: List[str] = None
    follow_redirects: bool = True
    verify_ssl: bool = True
    headers: Dict[str, str] = None

    def __post_init__(self):
        if self.proxy_list is None:
            self.proxy_list = []
        if self.user_agents is None:
            self.user_agents = [
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            ]
        if self.headers is None:
            self.headers = {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
                "Accept-Encoding": "gzip, deflate",
                "Connection": "keep-alive",
            }


class RateLimiter:
    """Token bucket rate limiter."""

    def __init__(self, rate: float):
        self.rate = rate
        self.tokens = rate
        self.last_update = time.monotonic()

    async def acquire(self):
        while True:
            now = time.monotonic()
            elapsed = now - self.last_update
            self.tokens = min(self.rate, self.tokens + elapsed * self.rate)
            if self.tokens >= 1:
                self.tokens -= 1
                self.last_update = now
                return
            await asyncio.sleep(0.01)


class WebScraper:
    """
    Production-ready web scraper with:
    - Async HTTP with connection pooling
    - Automatic retry with exponential backoff
    - Rate limiting
    - Proxy rotation
    - User agent rotation
    - Multiple export formats (JSON, CSV, JSONL)
    - Progress tracking
    - Pagination support
    """

    def __init__(self, config: Optional[ScraperConfig] = None):
        self.config = config or ScraperConfig()
        self.rate_limiter = RateLimiter(self.config.rate_limit)
        self.client: Optional[httpx.AsyncClient] = None
        self.session_cookies: Dict[str, str] = {}
        self._proxy_index = 0

    async def __aenter__(self):
        await self._create_client()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def _create_client(self):
        """Create HTTP client with connection pooling."""
        limits = httpx.Limits(max_connections=10, max_keepalive_connections=5)
        timeout = httpx.Timeout(self.config.timeout)

        proxy = None
        if self.config.use_proxy and self.config.proxy_list:
            proxy = self.config.proxy_list[self._proxy_index % len(self.config.proxy_list)]
            self._proxy_index += 1

        self.client = httpx.AsyncClient(
            limits=limits,
            timeout=timeout,
            follow_redirects=self.config.follow_redirects,
            verify=self.config.verify_ssl,
            proxy=proxy,
            headers=self.config.headers,
            cookies=self.session_cookies,
        )

    async def close(self):
        """Close the HTTP client."""
        if self.client:
            await self.client.aclose()
            self.client = None

    def _get_headers(self) -> Dict[str, str]:
        """Get headers with rotated user agent."""
        headers = self.config.headers.copy()
        headers["User-Agent"] = random.choice(self.config.user_agents)
        return headers

    @retry(
        wait=wait_exponential(multiplier=1, min=1, max=10),
        stop=stop_after_attempt(3),
        retry=retry_if_exception_type((httpx.RequestError, httpx.TimeoutException)),
        reraise=True,
    )
    async def _fetch(self, url: str) -> httpx.Response:
        """Fetch a URL with retry logic."""
        await self.rate_limiter.acquire()
        headers = self._get_headers()
        response = await self.client.get(url, headers=headers)
        response.raise_for_status()
        return response

    def parse(self, html: str, selectors: Dict[str, str], base_url: str = "") -> Dict[str, Any]:
        """
        Parse HTML using CSS selectors.

        Selectors format:
        - "field": "css_selector" -> extracts text
        - "field": "css_selector::text" -> extracts text (explicit)
        - "field": "css_selector::attr(href)" -> extracts attribute
        - "field": "css_selector::html" -> extracts inner HTML
        """
        soup = BeautifulSoup(html, "lxml")
        result = {}

        for field, selector in selectors.items():
            try:
                if "::" in selector:
                    css_selector, pseudo = selector.split("::", 1)
                else:
                    css_selector, pseudo = selector, "text"

                elements = soup.select(css_selector)

                if not elements:
                    result[field] = None
                    continue

                if pseudo == "text":
                    values = [el.get_text(strip=True) for el in elements]
                elif pseudo.startswith("attr("):
                    attr_name = pseudo[5:-1]  # attr(href) -> href
                    values = [el.get(attr_name) for el in elements]
                elif pseudo == "html":
                    values = [str(el) for el in elements]
                else:
                    values = [el.get_text(strip=True) for el in elements]

                # Resolve relative URLs
                if pseudo.startswith("attr(") and attr_name in ("href", "src"):
                    values = [urljoin(base_url, v) if v else None for v in values]

                # Return single value if only one, else list
                result[field] = values[0] if len(values) == 1 else values

            except Exception as e:
                logger.warning(f"Failed to parse {field} with selector {selector}: {e}")
                result[field] = None

        return result

    async def scrape(
        self,
        url: str,
        selectors: Dict[str, str],
        pagination: Optional[str] = None,
        max_pages: int = 1,
        item_selector: Optional[str] = None,
        transform: Optional[Callable[[Dict], Dict]] = None,
    ) -> List[ScrapedItem]:
        """
        Scrape a single page or multiple pages with pagination.

        Args:
            url: Starting URL
            selectors: CSS selectors for data extraction
            pagination: CSS selector for next page link
            max_pages: Maximum pages to scrape
            item_selector: If set, scrape multiple items per page using this selector
            transform: Optional function to transform each item
        """
        results = []
        current_url = url
        pages_scraped = 0

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            console=console,
        ) as progress:
            task = progress.add_task(f"Scraping {urlparse(url).netloc}", total=max_pages)

            while current_url and pages_scraped < max_pages:
                try:
                    response = await self._fetch(current_url)
                    html = response.text

                    if item_selector:
                        # Multiple items per page
                        soup = BeautifulSoup(html, "lxml")
                        items = soup.select(item_selector)

                        for item_el in items:
                            item_html = str(item_el)
                            data = self.parse(item_html, selectors, base_url=current_url)
                            if transform:
                                data = transform(data)
                            results.append(ScrapedItem(
                                url=current_url,
                                data=data,
                                timestamp=time.time(),
                                status_code=response.status_code,
                            ))
                    else:
                        # Single item per page
                        data = self.parse(html, selectors, base_url=current_url)
                        if transform:
                            data = transform(data)
                        results.append(ScrapedItem(
                            url=current_url,
                            data=data,
                            timestamp=time.time(),
                            status_code=response.status_code,
                        ))

                    pages_scraped += 1
                    progress.update(task, advance=1, description=f"Scraped page {pages_scraped}/{max_pages}")

                    # Handle pagination
                    if pagination and pages_scraped < max_pages:
                        soup = BeautifulSoup(html, "lxml")
                        next_link = soup.select_one(pagination)
                        if next_link and next_link.get("href"):
                            current_url = urljoin(current_url, next_link["href"])
                        else:
                            break
                    else:
                        break

                except Exception as e:
                    logger.error(f"Failed to scrape {current_url}: {e}")
                    if pages_scraped == 0:
                        raise
                    break

        return results

    def export_json(self, items: List[ScrapedItem], filepath: str):
        """Export to JSON file."""
        data = [asdict(item) for item in items]
        Path(filepath).write_text(json.dumps(data, indent=2, ensure_ascii=False))
        console.print(f"[green]Exported {len(items)} items to {filepath}[/green]")

    def export_jsonl(self, items: List[ScrapedItem], filepath: str):
        """Export to JSONL file (one JSON per line)."""
        with open(filepath, "w", encoding="utf-8") as f:
            for item in items:
                f.write(json.dumps(asdict(item), ensure_ascii=False) + "\n")
        console.print(f"[green]Exported {len(items)} items to {filepath}[/green]")

    def export_csv(self, items: List[ScrapedItem], filepath: str):
        """Export to CSV file."""
        if not items:
            console.print("[yellow]No items to export[/yellow]")
            return

        # Flatten data for CSV
        rows = []
        for item in items:
            row = {"url": item.url, "timestamp": item.timestamp, "status_code": item.status_code}
            row.update(item.data)
            rows.append(row)

        # Get all unique keys
        fieldnames = set()
        for row in rows:
            fieldnames.update(row.keys())
        fieldnames = sorted(fieldnames)

        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)

        console.print(f"[green]Exported {len(items)} items to {filepath}[/green]")


# CLI Entry Point
async def main():
    import argparse

    parser = argparse.ArgumentParser(description="Web Scraper - Extract data from websites")
    parser.add_argument("--url", required=True, help="URL to scrape")
    parser.add_argument("--selectors", required=True, help="JSON file with CSS selectors")
    parser.add_argument("--pagination", help="CSS selector for next page")
    parser.add_argument("--item-selector", help="CSS selector for multiple items per page")
    parser.add_argument("--max-pages", type=int, default=1, help="Maximum pages to scrape")
    parser.add_argument("--rate-limit", type=float, default=1.0, help="Requests per second")
    parser.add_argument("--output", default="output.json", help="Output file path")
    parser.add_argument("--format", choices=["json", "jsonl", "csv"], default="json", help="Output format")
    parser.add_argument("--proxy", action="append", help="Proxy URLs (can specify multiple)")

    args = parser.parse_args()

    # Load selectors from JSON file
    with open(args.selectors) as f:
        selectors = json.load(f)

    config = ScraperConfig(
        rate_limit=args.rate_limit,
        proxy_list=args.proxy or [],
        use_proxy=bool(args.proxy),
    )

    async with WebScraper(config) as scraper:
        items = await scraper.scrape(
            url=args.url,
            selectors=selectors,
            pagination=args.pagination,
            max_pages=args.max_pages,
            item_selector=args.item_selector,
        )

        if args.format == "json":
            scraper.export_json(items, args.output)
        elif args.format == "jsonl":
            scraper.export_jsonl(items, args.output)
        elif args.format == "csv":
            scraper.export_csv(items, args.output)

        console.print(f"[bold green]Done! Scraped {len(items)} items[/bold green]")


if __name__ == "__main__":
    asyncio.run(main())