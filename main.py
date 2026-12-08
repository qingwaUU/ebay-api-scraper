#!/usr/bin/env python3
"""eBay API Scraper — free command-line tool (search + item details).

Uses the official eBay Buy Browse API with your own free eBay developer
keys (EBAY_APP_ID / EBAY_CERT_ID environment variables).

Free self-hosted version. A managed hosted version (built-in credentials,
large batch runs, seller listings, new-listings monitoring, sold listings,
MCP) runs on Apify:
https://apify.com/commanding_hotdog/ebay-api-scraper

Commands
--------
  search    Search listings by keyword with filters and sorting.
  details   Fetch full item details by item URL / numeric ID / v1| ID.

Examples
--------
  python main.py search "mechanical keyboard" --max-items 50 --sort priceAsc
  python main.py search "rtx 4090" --min-price 300 --max-price 800 --condition NEW
  python main.py details https://www.ebay.com/itm/123456789012
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys

from ebay_client import (
    MARKETPLACE_CURRENCY,
    EbayClient,
    build_filter_string,
    normalize_detail,
    normalize_summary,
    parse_item_reference,
)

MAX_PAGE_SIZE = 200
MAX_ITEMS_CAP = 200  # free version cap; large batch runs are a hosted feature
MAX_SEARCH_WINDOW = 10_000
MAX_VARIANTS = 200  # variation-group expansion cap
SORT_MAP = {
    "bestMatch": None,
    "priceAsc": "price",
    "priceDesc": "-price",
    "newlyListed": "newlyListed",
}


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _log(msg: str) -> None:
    print(msg, file=sys.stderr)


async def run_search(client: EbayClient, args: argparse.Namespace) -> list[dict]:
    """Run one search query and return deduplicated normalised summaries."""
    marketplace = args.marketplace
    currency, _ = MARKETPLACE_CURRENCY.get(marketplace, ("USD", "US"))

    filter_str = build_filter_string({
        "minPrice": args.min_price,
        "maxPrice": args.max_price,
        "priceCurrency": currency,
        "conditions": args.condition or [],
        "buyingOptions": args.buying_option or [],
        "sellers": args.seller or [],
        "freeShippingOnly": args.free_shipping,
        "returnsAcceptedOnly": args.returns_accepted,
        "searchInDescription": args.search_in_description,
        "itemLocationCountry": args.item_location_country or None,
    })

    sort_value = SORT_MAP.get(args.sort)
    max_items = max(1, min(MAX_ITEMS_CAP, args.max_items))
    results: list[dict] = []
    seen_ids: set[str] = set()
    offset = 0

    while len(results) < max_items:
        remaining = max_items - len(results)
        page_limit = min(MAX_PAGE_SIZE, remaining)
        if offset + page_limit > MAX_SEARCH_WINDOW:
            _log("Search window exhausted (10,000 item cap).")
            break

        page = await client.search_page(
            q=args.query,
            category_ids=args.category or None,
            gtin=args.gtin or None,
            epid=args.epid or None,
            filter_str=filter_str,
            sort=sort_value,
            limit=page_limit,
            offset=offset,
        )
        summaries = page.get("itemSummaries") or []
        total = page.get("total")
        if not summaries:
            break

        ctx = {"marketplace": marketplace, "scrapedAt": _utc_now_iso()}
        for raw in summaries:
            item_id = raw.get("itemId")
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            results.append(normalize_summary(raw, ctx))
            if len(results) >= max_items:
                break

        _log(f"query={args.query!r} offset={offset} fetched={len(summaries)} "
             f"collected={len(results)}/{max_items} total={total}")
        offset += len(summaries)
        if offset >= (total or 0):
            break

    return results


async def run_details(client: EbayClient, args: argparse.Namespace) -> list[dict]:
    """Fetch detail records for a list of item references."""
    ctx = {"marketplace": args.marketplace, "scrapedAt": _utc_now_iso()}
    results: list[dict] = []

    for ref in args.items:
        try:
            kind, value = parse_item_reference(ref)
            if kind == "v1":
                raw = await client.get_item(value)
                results.append(normalize_detail(raw, ctx))
                continue
            try:
                raw = await client.get_item_by_legacy_id(value)
                results.append(normalize_detail(raw, ctx))
            except Exception as exc:  # noqa: BLE001
                # Variation (item-group) listings: the numeric id in the URL
                # is the group id, which the legacy endpoint rejects with
                # error 11006. Fall back to the group endpoint and emit every
                # variant as its own detail record.
                if "11006" not in str(exc):
                    raise
                group = await client.get_items_by_item_group(value)
                variants = (group.get("items") or [])[:MAX_VARIANTS]
                _log(f"{ref!r} is a variation group — expanded to "
                     f"{len(variants)} variant records.")
                results.extend(normalize_detail(v, ctx) for v in variants)
        except Exception as exc:  # noqa: BLE001 — one failure must not kill the run
            _log(f"detail failed for {ref!r}: {exc}")

    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ebay-api-scraper",
        description="Free eBay Buy Browse API CLI: search listings + item details.",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--marketplace", default="EBAY_US",
                        help="eBay marketplace id (default: EBAY_US)")
    common.add_argument("--ship-to-country", default="",
                        help="contextual ship-to country, e.g. US")
    common.add_argument("--ship-to-zip", default="",
                        help="contextual ship-to zip, e.g. 10001")
    common.add_argument("--app-id", default="",
                        help="eBay App ID (default: EBAY_APP_ID env var)")
    common.add_argument("--cert-id", default="",
                        help="eBay Cert ID (default: EBAY_CERT_ID env var)")

    sub = parser.add_subparsers(dest="command", required=True)

    p_search = sub.add_parser("search", parents=[common],
                              help="Search listings by keyword")
    p_search.add_argument("query", help="Search keywords, e.g. 'mechanical keyboard'")
    p_search.add_argument("--gtin", default="", help="Search by GTIN instead of keywords")
    p_search.add_argument("--epid", default="", help="Search by ePID instead of keywords")
    p_search.add_argument("--category", action="append", default=[],
                          help="eBay category id (repeatable)")
    p_search.add_argument("--min-price", type=float, default=None, help="Minimum price")
    p_search.add_argument("--max-price", type=float, default=None, help="Maximum price")
    p_search.add_argument("--condition", action="append", default=[],
                          help="Condition filter: NEW, LIKE_NEW, VERY_GOOD, GOOD, "
                               "ACCEPTABLE, UNSPECIFIED (repeatable)")
    p_search.add_argument("--buying-option", action="append", default=[],
                          help="FIXED_PRICE, AUCTION, BEST_OFFER (repeatable)")
    p_search.add_argument("--seller", action="append", default=[],
                          help="Restrict to seller user ids (repeatable)")
    p_search.add_argument("--free-shipping", action="store_true",
                          help="Only items with free shipping")
    p_search.add_argument("--returns-accepted", action="store_true",
                          help="Only items accepting returns")
    p_search.add_argument("--search-in-description", action="store_true",
                          help="Also match keywords in item descriptions")
    p_search.add_argument("--item-location-country", default="",
                          help="Only items located in this country, e.g. US")
    p_search.add_argument("--sort", default="bestMatch",
                          choices=sorted(SORT_MAP), help="Result ordering")
    p_search.add_argument("--max-items", type=int, default=50,
                          help="Max results (free version cap: 200)")

    p_details = sub.add_parser("details", parents=[common],
                               help="Fetch full item details")
    p_details.add_argument("items", nargs="+",
                           help="Item URLs, numeric item IDs or v1|... IDs")

    return parser


def main() -> int:
    args = build_parser().parse_args()

    app_id = (args.app_id or os.environ.get("EBAY_APP_ID") or "").strip()
    cert_id = (args.cert_id or os.environ.get("EBAY_CERT_ID") or "").strip()
    if not app_id or not cert_id:
        _log("eBay API credentials missing. Set the EBAY_APP_ID and "
             "EBAY_CERT_ID environment variables (free keys: "
             "https://developer.ebay.com).")
        return 2

    async def run() -> list[dict]:
        client = EbayClient(
            app_id=app_id,
            cert_id=cert_id,
            marketplace=args.marketplace,
            ship_to_country=args.ship_to_country,
            ship_to_zip=args.ship_to_zip,
            log=_log,
        )
        try:
            if args.command == "search":
                return await run_search(client, args)
            return await run_details(client, args)
        finally:
            await client.aclose()

    records = asyncio.run(run())
    json.dump(records, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")
    _log(f"Done — {len(records)} record(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
