# Python Automation Scripts Pack

**20+ Production-Ready Python Scripts for Web, File, API & Data Automation**

Save 100+ hours of repetitive work. Ready to use, customize, and deploy.

---

## 📦 What's Included

### Web Automation (5 scripts)
| Script | Description | Use Case |
|--------|-------------|----------|
| `web_scraper.py` | Robust scraper with retry, rate-limiting, proxy support | E-commerce monitoring, lead gen |
| `form_automator.py` | Selenium-based form filling & submission | Testing, data entry, applications |
| `screenshot_monitor.py` | Scheduled screenshots with change detection | Competitor tracking, uptime visual |
| `social_media_scraper.py` | Twitter/LinkedIn/Reddit data extraction | Market research, sentiment analysis |
| `seo_auditor.py` | Technical SEO audit (meta, headers, speed, schema) | Site audits, client reports |

### File & Data Processing (6 scripts)
| Script | Description | Use Case |
|--------|-------------|----------|
| `bulk_rename.py` | Regex-based bulk file renaming with preview | Media organization, dev workflows |
| `csv_processor.py` | Merge, split, clean, transform large CSVs | Data prep, ETL pipelines |
| `pdf_toolkit.py` | Merge, split, extract text, OCR, watermark | Document automation, legal/admin |
| `image_optimizer.py` | Batch resize, convert, compress, webp/avif | Web performance, asset pipelines |
| `excel_automator.py` | Read/write/format Excel with openpyxl | Reporting, financial models |
| `json_transformer.py` | Query, filter, reshape JSON with JMESPath | API response processing |

### API & Integration (5 scripts)
| Script | Description | Use Case |
|--------|-------------|----------|
| `api_client.py` | Typed HTTP client with auth, retry, caching | Microservice integration |
| `webhook_receiver.py` | Flask/FastAPI webhook handler with verification | Stripe, GitHub, Slack integrations |
| `graphql_client.py` | GraphQL client with introspection & codegen | Modern API consumption |
| `rate_limiter.py` | Token bucket / sliding window for API calls | Respect API limits, avoid bans |
| `oauth_helper.py` | OAuth2 flow automation (Google, GitHub, Microsoft) | User authentication, token refresh |

### System & DevOps (4 scripts)
| Script | Description | Use Case |
|--------|-------------|----------|
| `backup_orchestrator.py` | Incremental backup to S3/GDrive/Azure with encryption | Disaster recovery |
| `log_analyzer.py` | Parse, filter, alert on log patterns (regex/ML) | Debugging, security monitoring |
| `process_monitor.py` | Watch processes, restart on crash, notify | Service reliability |
| `deploy_automation.py` | Zero-downtime deploy with health checks | CI/CD pipelines |

---

## 🚀 Quick Start

```bash
# Clone and install
git clone https://github.com/yourusername/python-automation-pack
cd python-automation-pack
pip install -r requirements.txt

# Run any script
python scripts/web_scraper.py --url https://example.com --selector ".product"
python scripts/csv_processor.py --input data.csv --clean --output clean.csv
```

---

## 🎯 Example: Web Scraper

```python
from scripts.web_scraper import WebScraper

scraper = WebScraper(
    rate_limit=2,          # requests/second
    max_retries=3,
    timeout=30,
    use_proxy=True
)

data = scraper.scrape(
    url="https://shop.example.com/products",
    selectors={
        "name": ".product-title",
        "price": ".price::text",
        "rating": "[data-rating]::attr(data-rating)"
    },
    pagination=".next-page",
    max_pages=10
)

scraper.export_json("products.json")
scraper.export_csv("products.csv")
```

---

## 📋 Requirements

- Python 3.10+
- Dependencies in `requirements.txt`:
  - `requests`, `httpx` - HTTP clients
  - `beautifulsoup4`, `lxml` - HTML parsing
  - `selenium`, `webdriver-manager` - Browser automation
  - `pandas`, `openpyxl` - Data processing
  - `pillow` - Image processing
  - `pypdf`, `pdfplumber` - PDF handling
  - `python-dotenv` - Config management
  - `tenacity` - Retry logic
  - `rich` - Beautiful CLI output

---

## 💰 Pricing

| License | Price | Includes |
|---------|-------|----------|
| **Personal** | $19 | All scripts, personal use, 1 year updates |
| **Team (5 seats)** | $79 | Commercial use, priority support, lifetime updates |
| **Enterprise** | $299 | Unlimited seats, custom scripts, SLA, onboarding |

---

## 🛠 Customization

Each script is modular and configurable via:
- `.env` files for credentials
- YAML config files for complex workflows
- CLI arguments for one-off runs
- Python API for embedding in your projects

```python
# Extend any script
from scripts.web_scraper import WebScraper

class MyScraper(WebScraper):
    def parse_product(self, element):
        # Custom parsing logic
        return {...}
```

---

## 📄 License

MIT License - Use commercially, modify, distribute.

---

## 🤝 Support

- **Issues**: GitHub Issues for bugs
- **Email**: support@example.com for licensing
- **Discord**: Community help & requests

---

## 📈 Roadmap

- [ ] Async/await versions for all I/O scripts
- [ ] Docker images for each script
- [ ] GitHub Actions workflow templates
- [ ] VS Code extension for script discovery
- [ ] Web UI for non-technical users

---

**Ready to automate? Get the pack and start saving hours today.**