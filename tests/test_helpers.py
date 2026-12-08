"""Unit tests for ebay_client.py pure helpers (no network needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ebay_client import (  # noqa: E402
    _price_dict,
    build_filter_string,
    normalize_detail,
    normalize_summary,
    parse_item_reference,
)


def test_build_filter_string_price_and_flags():
    f = build_filter_string({
        "minPrice": 10, "maxPrice": 50, "priceCurrency": "USD",
        "conditions": ["NEW"], "buyingOptions": ["FIXED_PRICE"],
        "sellers": ["some_seller"], "freeShippingOnly": True,
        "returnsAcceptedOnly": True, "searchInDescription": True,
        "itemLocationCountry": "US",
    })
    assert "price:[10..50]" in f
    assert "priceCurrency:USD" in f
    assert "conditions:{NEW}" in f
    assert "buyingOptions:{FIXED_PRICE}" in f
    assert "sellers:{some_seller}" in f
    assert "maxDeliveryCost:0" in f
    assert "returnsAccepted:true" in f
    assert "searchInDescription:true" in f
    assert "itemLocationCountry:US" in f


def test_build_filter_string_empty():
    assert build_filter_string({}) == ""
    assert build_filter_string({"minPrice": None, "maxPrice": None}) == ""


def test_build_filter_string_open_high():
    f = build_filter_string({"maxPrice": 100})
    assert "price:[..100]" in f


def test_parse_item_reference_variants():
    assert parse_item_reference("v1|1234567890123456789") == ("v1", "v1|1234567890123456789")
    assert parse_item_reference("123456789012") == ("legacy", "123456789012")
    assert parse_item_reference(
        "https://www.ebay.com/itm/Some-Title/123456789012"
    ) == ("legacy", "123456789012")
    assert parse_item_reference(
        "https://www.ebay.com/itm/123456789012?hash=abc"
    ) == ("legacy", "123456789012")


def test_parse_item_reference_invalid():
    for bad in ("", "not-an-id", "12345", "https://example.com/itm/xx"):
        try:
            parse_item_reference(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad!r}")


def test_price_dict():
    assert _price_dict(None) == {"value": None, "currency": None}
    p = _price_dict({"value": "19.99", "currency": "USD"})
    assert p["value"] == 19.99 and p["currency"] == "USD"
    assert _price_dict({"value": "oops", "currency": "USD"})["value"] is None


def test_normalize_summary_shape():
    raw = {
        "itemId": "v1|1|0", "legacyItemId": "123", "title": "Widget",
        "price": {"value": "5.00", "currency": "USD"},
        "condition": "New", "conditionId": "1000",
        "buyingOptions": ["FIXED_PRICE"],
        "itemWebUrl": "https://example", "image": {"imageUrl": "https://img"},
        "seller": {"username": "bob", "feedbackScore": 10, "feedbackPercentage": 99.0},
        "itemLocation": {"city": "NYC", "country": "US"},
        "categories": [{"categoryId": "1", "categoryName": "Stuff"}],
        "shippingOptions": [{"shippingCostType": "FIXED",
                             "shippingCost": {"value": "0", "currency": "USD"},
                             "minEstimatedDeliveryDate": "2026-01-01",
                             "maxEstimatedDeliveryDate": "2026-01-05"}],
    }
    out = normalize_summary(raw, {"marketplace": "EBAY_US", "scrapedAt": "t"})
    assert out["recordType"] == "listing"
    assert out["priceText"] == "5.00 USD"
    assert out["seller"]["username"] == "bob"
    assert out["shippingOptions"][0]["costValue"] == "0"
    assert out["marketplace"] == "EBAY_US"


def test_normalize_detail_shape():
    raw = {
        "itemId": "v1|1|0", "title": "Widget",
        "price": {"value": "5.00", "currency": "USD"},
        "description": "<p>Hello <b>world</b></p>",
        "localizedAspects": [{"name": "Brand", "value": "Acme"}],
        "estimatedAvailabilities": [
            {"estimatedAvailableQuantity": 3, "estimatedSoldQuantity": 7}],
        "returnTerms": {"returnsAccepted": True,
                        "returnPeriod": {"value": 30, "unit": "DAY"}},
        "additionalImages": [{"imageUrl": "https://img2"}],
    }
    out = normalize_detail(raw, {"marketplace": "EBAY_US", "scrapedAt": "t"})
    assert out["recordType"] == "detail"
    assert out["descriptionText"] == "Hello world"
    assert out["itemSpecifics"]["Brand"] == ["Acme"]
    assert out["estimatedAvailableQuantity"] == 3
    assert out["estimatedSoldQuantity"] == 7
    assert out["returnTerms"]["returnsAccepted"] is True
    assert out["additionalImages"] == ["https://img2"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"PASS {name}")
    print("all tests passed")
