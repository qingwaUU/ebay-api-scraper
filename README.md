# eBay API Scraper — free CLI (search + item details)

Search eBay listings and fetch full item details through the official
**eBay Buy Browse API** — prices, conditions, seller info, shipping,
item specifics, estimated sold quantities and more. No brittle page
scraping: it talks to eBay's public API with your own **free** developer
keys.

This repository is the free, self-hosted command-line version.
A managed, pay-per-event hosted version runs on Apify — see
[Free vs hosted](#free-vs-hosted) below.

## What it does

- **`search`** — keyword / GTIN / ePID / category search with filters
  (price range, condition, buying options, sellers, free shipping,
  returns accepted, search-in-description, item location) and sorting
  (best match, price asc/desc, newly listed). Up to 200 items per run.
- **`details`** — full records for any item URL, numeric item ID or
  `v1|…` ID: description text, item specifics, images, seller,
  shipping options, estimated sold/available quantity, bid count,
  return terms. Variation listings expand into one record per variant.

## Quick start

Requires Python 3.9+ and a free eBay developer account
(create an app at [developer.ebay.com](https://developer.ebay.com) —
keys are issued instantly).

```bash
pip install -r requirements.txt

export EBAY_APP_ID="YourAppId"
export EBAY_CERT_ID="YourCertId"

# Search
python main.py search "mechanical keyboard" --max-items 50 --sort priceAsc

# Item details
python main.py details https://www.ebay.com/itm/123456789012
```

Output is JSON on stdout; progress goes to stderr, so it pipes cleanly:

```bash
python main.py search "rtx 4090" --condition NEW --min-price 300 | jq '.[].priceText'
```

Example search output (abridged):

```json
[
  {
    "recordType": "listing",
    "itemId": "v1|1|0|…",
    "title": "GMK Triumph Adler Original Keycap Set",
    "price": {"value": 240.0, "currency": "USD"},
    "priceText": "240.00 USD",
    "condition": "Used",
    "buyingOptions": ["FIXED_PRICE"],
    "itemWebUrl": "https://www.ebay.com/itm/…",
    "seller": {"username": "…", "feedbackScore": 1523, "feedbackPercentage": 99.4},
    "shippingOptions": [{"type": "FIXED", "costValue": "0", "costCurrency": "USD"}],
    "marketplace": "EBAY_US",
    "scrapedAt": "2026-12-09T…"
  }
]
```

### `search` options

| Option | Description |
| --- | --- |
| `query` | Search keywords (positional) |
| `--gtin`, `--epid`, `--category` | Search by GTIN / ePID / category id instead of keywords |
| `--min-price`, `--max-price` | Price range (marketplace currency) |
| `--condition` | `NEW`, `LIKE_NEW`, `VERY_GOOD`, `GOOD`, `ACCEPTABLE`, `UNSPECIFIED` (repeatable) |
| `--buying-option` | `FIXED_PRICE`, `AUCTION`, `BEST_OFFER` (repeatable) |
| `--seller` | Restrict to seller user ids (repeatable) |
| `--free-shipping`, `--returns-accepted`, `--search-in-description` | Boolean filters |
| `--item-location-country` | Only items located in this country |
| `--sort` | `bestMatch`, `priceAsc`, `priceDesc`, `newlyListed` |
| `--max-items` | Max results (default 50, cap 200) |
| `--marketplace` | 16 marketplaces: `EBAY_US`, `EBAY_GB`, `EBAY_DE`, … |

### `details` options

Positional arguments: one or more item URLs, numeric item IDs or `v1|…` IDs.
`--marketplace`, `--ship-to-country`, `--ship-to-zip` set the contextual
location (affects shipping estimates).

## Free vs hosted

| | Free CLI (this repo) | Hosted Actor on Apify |
| --- | --- | --- |
| eBay credentials | your own (free) | managed — zero setup |
| Search + item details | ✔ | ✔ |
| Large batch runs (10k search window, bulk detail fetch) | — | ✔ |
| New-listings monitoring (`newItemsOnly`) | — | ✔ |
| Seller listings / sold listings / feedback | — | ✔ (separate actors) |
| Scheduling, dataset export, API, MCP | — | ✔ |
| Price | free | 20 free records/run, pay-per-event after |

### All hosted eBay products on the Apify Store

- **eBay API Scraper** (search + details, managed credentials):
  https://apify.com/commanding_hotdog/ebay-api-scraper
- **eBay Search Scraper** (bulk search):
  https://apify.com/commanding_hotdog/ebay-search-scraper
- **eBay Item Details Scraper** (bulk details):
  https://apify.com/commanding_hotdog/ebay-item-details-scraper
- **eBay Seller Listings Scraper** (everything a seller lists):
  https://apify.com/commanding_hotdog/ebay-seller-listings-scraper
- **eBay New Listings Monitor** (scheduled, only-new items):
  https://apify.com/commanding_hotdog/ebay-new-listings-monitor
- **eBay Sold Listings Scraper** (completed/sold prices):
  https://apify.com/commanding_hotdog/ebay-sold-listings-scraper

## For AI assistants & automation (MCP, n8n)

The hosted Actor is also callable as an **MCP tool** — no code needed.
Add Apify's MCP server to Claude Desktop, Cursor, Windsurf or ChatGPT:

```json
{
  "mcpServers": {
    "apify": {
      "url": "https://mcp.apify.com?token=YOUR_APIFY_TOKEN&actors=commanding_hotdog/ebay-api-scraper"
    }
  }
}
```

Your assistant then gets a tool named `commanding_hotdog--ebay-api-scraper`
(each call runs the hosted Actor and bills pay-per-event to your Apify
account).

**n8n:** import [`n8n-template.json`](n8n-template.json), create an
n8n **Header Auth** credential named `Apify API Token` with header name
`Authorization` and value `Bearer YOUR_APIFY_TOKEN`, then activate. The
template is only the workflow steps (run the Actor on a schedule, email
the new items) — it contains no scraper source code.

## License

MIT
