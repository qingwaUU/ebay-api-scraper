"""eBay Buy Browse API client: OAuth2 token management, retry, rate limiting.

Pure helper functions (build_filter_string, parse_item_reference,
normalize_summary, normalize_detail) are deliberately kept dependency-light
so they can be unit-tested without network access.
"""
from __future__ import annotations

import asyncio
import base64
import html
import re
import time
from typing import Any, Optional

import httpx

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
ITEM_URL = "https://api.ebay.com/buy/browse/v1/item"
ITEM_BY_LEGACY_URL = "https://api.ebay.com/buy/browse/v1/item/get_item_by_legacy_id"
ITEM_GROUP_URL = "https://api.ebay.com/buy/browse/v1/item/get_items_by_item_group"

MARKETPLACE_CURRENCY: dict[str, tuple[str, str]] = {
    "EBAY_US": ("USD", "US"),
    "EBAY_GB": ("GBP", "GB"),
    "EBAY_DE": ("EUR", "DE"),
    "EBAY_FR": ("EUR", "FR"),
    "EBAY_IT": ("EUR", "IT"),
    "EBAY_ES": ("EUR", "ES"),
    "EBAY_AT": ("EUR", "AT"),
    "EBAY_BE": ("EUR", "BE"),
    "EBAY_NL": ("EUR", "NL"),
    "EBAY_IE": ("EUR", "IE"),
    "EBAY_CH": ("CHF", "CH"),
    "EBAY_PL": ("PLN", "PL"),
    "EBAY_CA": ("CAD", "CA"),
    "EBAY_AU": ("AUD", "AU"),
    "EBAY_HK": ("HKD", "HK"),
    "EBAY_SG": ("SGD", "SG"),
}

MAX_RETRIES = 4
REQUESTS_PER_SECOND = 8
MIN_REQUEST_INTERVAL = 1.0 / REQUESTS_PER_SECOND
TOKEN_REFRESH_MARGIN_SECONDS = 60
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_DESCRIPTION_TEXT = 20_000


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested)
# ---------------------------------------------------------------------------

def build_filter_string(cfg: dict[str, Any]) -> str:
    """Build the eBay Browse API ``filter`` parameter from a config dict.

    Recognised cfg keys: minPrice, maxPrice, priceCurrency, conditions,
    buyingOptions, sellers, freeShippingOnly, returnsAcceptedOnly,
    searchInDescription, itemLocationCountry.
    """
    parts: list[str] = []

    min_price = cfg.get("minPrice")
    max_price = cfg.get("maxPrice")
    if min_price is not None or max_price is not None:
        low = "" if min_price is None else str(min_price)
        high = "" if max_price is None else str(max_price)
        currency = cfg.get("priceCurrency") or "USD"
        parts.append(f"price:[{low}..{high}]")
        parts.append(f"priceCurrency:{currency}")

    conditions = cfg.get("conditions") or []
    if conditions:
        parts.append("conditions:{" + "|".join(conditions) + "}")

    buying_options = cfg.get("buyingOptions") or []
    if buying_options:
        parts.append("buyingOptions:{" + "|".join(buying_options) + "}")

    sellers = cfg.get("sellers") or []
    if sellers:
        parts.append("sellers:{" + "|".join(sellers) + "}")

    if cfg.get("freeShippingOnly"):
        parts.append("maxDeliveryCost:0")

    if cfg.get("returnsAcceptedOnly"):
        parts.append("returnsAccepted:true")

    if cfg.get("searchInDescription"):
        parts.append("searchInDescription:true")

    item_country = cfg.get("itemLocationCountry")
    if item_country:
        parts.append(f"itemLocationCountry:{item_country}")

    return ",".join(parts)


_ITEM_URL_RE = re.compile(r"/itm/(?:[^/]+/)?(\d{6,})(?:[/?#]|$)")
_LEGACY_ID_RE = re.compile(r"^\d{6,}$")
_V1_ID_RE = re.compile(r"^v1\|")


def parse_item_reference(text: str) -> tuple[str, str]:
    """Parse an item reference into ``(kind, value)``.

    kind is ``"v1"`` for v1 pipe IDs, ``"legacy"`` for numeric IDs.
    Raises ValueError when the reference cannot be understood.
    """
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty item reference")

    if _V1_ID_RE.match(raw):
        return ("v1", raw)

    if _LEGACY_ID_RE.match(raw):
        return ("legacy", raw)

    match = _ITEM_URL_RE.search(raw)
    if match:
        return ("legacy", match.group(1))

    raise ValueError(f"Unrecognised item reference: {text!r}")


def _price_dict(price: dict[str, Any] | None) -> dict[str, Any]:
    price = price or {}
    value = price.get("value")
    try:
        value = float(value) if value is not None else None
    except (TypeError, ValueError):
        value = None
    return {"value": value, "currency": price.get("currency")}


def _shipping_slim(shipping_options: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    slim: list[dict[str, Any]] = []
    for opt in shipping_options or []:
        cost = opt.get("shippingCost") or {}
        slim.append({
            "type": opt.get("shippingCostType") or opt.get("type"),
            "costValue": cost.get("value"),
            "costCurrency": cost.get("currency"),
            "minDeliveryDate": opt.get("minEstimatedDeliveryDate"),
            "maxDeliveryDate": opt.get("maxEstimatedDeliveryDate"),
        })
    return slim


def _seller_slim(seller: dict[str, Any] | None) -> dict[str, Any]:
    seller = seller or {}
    return {
        "username": seller.get("username"),
        "feedbackScore": seller.get("feedbackScore"),
        "feedbackPercentage": seller.get("feedbackPercentage"),
    }


def _location_slim(location: dict[str, Any] | None) -> dict[str, Any]:
    location = location or {}
    return {"city": location.get("city"), "country": location.get("country")}


def normalize_summary(raw: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Normalise an itemSummary from the search endpoint into the output shape."""
    price = _price_dict(raw.get("price"))
    price_text = ""
    if price["value"] is not None:
        price_text = f"{price['value']:.2f} {price['currency'] or ''}".strip()

    image = raw.get("image") or {}
    categories = [
        {"categoryId": c.get("categoryId"), "categoryName": c.get("categoryName")}
        for c in (raw.get("categories") or [])
    ]

    return {
        "recordType": "listing",
        "itemId": raw.get("itemId"),
        "legacyItemId": raw.get("legacyItemId"),
        "title": raw.get("title"),
        "price": price,
        "priceText": price_text,
        "condition": raw.get("condition"),
        "conditionId": raw.get("conditionId"),
        "buyingOptions": raw.get("buyingOptions") or [],
        "itemWebUrl": raw.get("itemWebUrl"),
        "imageUrl": image.get("imageUrl"),
        "seller": _seller_slim(raw.get("seller")),
        "itemLocation": _location_slim(raw.get("itemLocation")),
        "categories": categories,
        "shippingOptions": _shipping_slim(raw.get("shippingOptions")),
        "itemCreationDate": raw.get("itemCreationDate"),
        "itemEndDate": raw.get("itemEndDate"),
        "marketplace": ctx.get("marketplace"),
        "scrapedAt": ctx.get("scrapedAt"),
    }


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:MAX_DESCRIPTION_TEXT]


def _aspects_to_dict(aspects: list[dict[str, Any]] | None) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for aspect in aspects or []:
        name = aspect.get("name")
        value = aspect.get("value")
        if not name:
            continue
        result.setdefault(name, [])
        if value is not None:
            result[name].append(str(value))
    return result


def normalize_detail(raw: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    """Normalise a full Item from the detail endpoint into the output shape."""
    price = _price_dict(raw.get("price"))
    price_text = ""
    if price["value"] is not None:
        price_text = f"{price['value']:.2f} {price['currency'] or ''}".strip()

    image = raw.get("image") or {}
    additional = [img.get("imageUrl") for img in (raw.get("additionalImages") or [])]

    description = raw.get("description") or raw.get("shortDescription") or ""
    description_text = _strip_html(description) if description else ""

    availabilities = raw.get("estimatedAvailabilities") or []
    estimated_available = None
    estimated_sold = None
    for avail in availabilities:
        if avail.get("estimatedAvailableQuantity") is not None:
            estimated_available = avail.get("estimatedAvailableQuantity")
        if avail.get("estimatedSoldQuantity") is not None:
            estimated_sold = avail.get("estimatedSoldQuantity")

    return_terms = raw.get("returnTerms") or {}
    return_period = return_terms.get("returnPeriod") or {}
    slim_return = {
        "returnsAccepted": return_terms.get("returnsAccepted"),
        "returnValue": return_period.get("value"),
        "returnUnit": return_period.get("unit"),
    }

    marketing = raw.get("marketingPrice") or {}

    return {
        "recordType": "detail",
        "itemId": raw.get("itemId"),
        "legacyItemId": raw.get("legacyItemId"),
        "title": raw.get("title"),
        "price": price,
        "priceText": price_text,
        "marketingPrice": {
            "originalPrice": _price_dict(marketing.get("originalPrice")),
            "discountAmount": _price_dict(marketing.get("discountAmount")),
            "discountPercentage": marketing.get("discountPercentage"),
        },
        "condition": raw.get("condition"),
        "conditionId": raw.get("conditionId"),
        "buyingOptions": raw.get("buyingOptions") or [],
        "itemWebUrl": raw.get("itemWebUrl"),
        "imageUrl": image.get("imageUrl"),
        "additionalImages": additional,
        "seller": _seller_slim(raw.get("seller")),
        "itemLocation": _location_slim(raw.get("itemLocation")),
        "categories": [
            {"categoryId": raw.get("categoryId"), "categoryName": raw.get("categoryPath")}
        ],
        "shippingOptions": _shipping_slim(raw.get("shippingOptions")),
        "itemCreationDate": raw.get("itemCreationDate"),
        "itemEndDate": raw.get("itemEndDate"),
        "marketplace": ctx.get("marketplace"),
        "scrapedAt": ctx.get("scrapedAt"),
        "description": description,
        "descriptionText": description_text,
        "itemSpecifics": _aspects_to_dict(raw.get("localizedAspects")),
        "brand": raw.get("brand"),
        "gtin": raw.get("gtin"),
        "mpn": raw.get("mpn"),
        "epid": raw.get("epid"),
        "estimatedSoldQuantity": estimated_sold,
        "estimatedAvailableQuantity": estimated_available,
        "bidCount": raw.get("bidCount"),
        "currentBidPrice": _price_dict(raw.get("currentBidPrice")),
        "returnTerms": slim_return,
    }


# ---------------------------------------------------------------------------
# Async client
# ---------------------------------------------------------------------------

class EbayClient:
    """Async eBay Browse API client with token caching, retry and rate limiting."""

    def __init__(
        self,
        app_id: str,
        cert_id: str,
        marketplace: str = "EBAY_US",
        ship_to_country: str = "",
        ship_to_zip: str = "",
        log=None,
    ) -> None:
        self.app_id = app_id
        self.cert_id = cert_id
        self.marketplace = marketplace
        self.currency, self.default_country = MARKETPLACE_CURRENCY.get(
            marketplace, ("USD", "US")
        )
        self.ship_to_country = (ship_to_country or "").strip()
        self.ship_to_zip = (ship_to_zip or "").strip()
        self.api_calls = 0
        self._log = log
        self._token: Optional[str] = None
        self._token_expiry: float = 0.0
        self._last_request_at: float = 0.0
        self._client = httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)

    # -- lifecycle ---------------------------------------------------------

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "EbayClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    # -- internals ---------------------------------------------------------

    def _debug(self, message: str) -> None:
        if self._log:
            self._log(message)

    async def _rate_limit(self) -> None:
        now = time.monotonic()
        wait = MIN_REQUEST_INTERVAL - (now - self._last_request_at)
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_request_at = time.monotonic()

    async def _get_token(self) -> str:
        if self._token and time.time() < self._token_expiry - TOKEN_REFRESH_MARGIN_SECONDS:
            return self._token

        basic = base64.b64encode(f"{self.app_id}:{self.cert_id}".encode()).decode()
        headers = {
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = {
            "grant_type": "client_credentials",
            "scope": "https://api.ebay.com/oauth/api_scope",
        }
        resp = await self._client.post(TOKEN_URL, headers=headers, data=data)
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload["access_token"]
        self._token_expiry = time.time() + int(payload.get("expires_in", 7200))
        self._debug("OAuth token acquired")
        return self._token

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            token = await self._get_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace,
            }
            if self.ship_to_country and self.ship_to_zip:
                headers["X-EBAY-C-ENDUSERCTX"] = (
                    f"contextualLocation=country={self.ship_to_country},"
                    f"zip={self.ship_to_zip}"
                )
            await self._rate_limit()
            self.api_calls += 1
            try:
                resp = await self._client.request(method, url, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_error = exc
                await asyncio.sleep(2 ** attempt)
                continue

            if resp.status_code in (429,) or resp.status_code >= 500:
                last_error = httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
                self._debug(f"Retryable HTTP {resp.status_code} on {url} (attempt {attempt + 1})")
                await asyncio.sleep(2 ** attempt)
                continue

            if resp.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}: {resp.text[:300]}",
                    request=resp.request,
                    response=resp,
                )

            self.api_calls += 0  # already incremented above
            return resp.json()

        raise RuntimeError(f"Request failed after {MAX_RETRIES + 1} attempts: {last_error}")

    # -- public API --------------------------------------------------------

    async def search_page(
        self,
        *,
        q: Optional[str] = None,
        category_ids: Optional[list[str]] = None,
        gtin: Optional[str] = None,
        epid: Optional[str] = None,
        filter_str: str = "",
        sort: Optional[str] = None,
        limit: int = 200,
        offset: int = 0,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if q:
            params["q"] = q
        if category_ids:
            params["category_ids"] = ",".join(category_ids)
        if gtin:
            params["gtin"] = gtin
        if epid:
            params["epid"] = epid
        if filter_str:
            params["filter"] = filter_str
        if sort:
            params["sort"] = sort
        return await self._request("GET", SEARCH_URL, params=params)

    async def get_item(self, item_id: str) -> dict[str, Any]:
        return await self._request("GET", f"{ITEM_URL}/{item_id}")

    async def get_item_by_legacy_id(self, legacy_item_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", ITEM_BY_LEGACY_URL, params={"legacy_item_id": legacy_item_id}
        )

    async def get_items_by_item_group(self, item_group_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", ITEM_GROUP_URL, params={"item_group_id": item_group_id}
        )
