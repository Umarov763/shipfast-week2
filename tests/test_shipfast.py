import datetime as dt
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from shipfast.api import ApiClient, ApiError
from shipfast.cleaning import CLEAN_COLUMNS, REJECT_COLUMNS, clean_shipments
from shipfast.events import delivery_metrics, read_events
from shipfast.parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight
from shipfast.report import REPORT_COLUMNS, carrier_report


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None), ("   ", None), ("-", None),
    ("n/a", None), ("NA", None), ("null", None), ("None", None),
    (42, Decimal("42.00")), (Decimal("12.5"), Decimal("12.50")), (Decimal("12.500"), Decimal("12.50")),
    ("125 000", Decimal("125000.00")), ("125\u00a0000", Decimal("125000.00")),
    ("125\u202f000", Decimal("125000.00")), ("125\u2009000", Decimal("125000.00")),
    ("1,250.50", Decimal("1250.50")), ("1.250,50", Decimal("1250.50")),
    ("12,5", Decimal("12.50")), ("125,000", Decimal("125000.00")),
    ("1.250.000", Decimal("1250000.00")), ("$12.50", Decimal("12.50")),
    ("98 000 so'm", Decimal("98000.00")), ("1000 som", Decimal("1000.00")),
    ("59 900 UZS", Decimal("59900.00")), ("1747.19 KZT", Decimal("1747.19")),
    ("-12.50", Decimal("-12.50")), ("-0.00", Decimal("0.00")),
])
def test_parse_amount_valid(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize("raw", [
    "12.345.67", "1,234.567", "1234,000", "12,34.56",
    "free", "UZS", "$", 12.5, True, Decimal("12.345"),
])
def test_parse_amount_invalid(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None),
    ("2026-11-03 14:22", dt.datetime(2026, 11, 3, 14, 22)),
    ("2026-11-03 14:22:05", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T09:22:05Z", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("2026-11-03T12:22:05+03:00", dt.datetime(2026, 11, 3, 14, 22, 5)),
    ("03.11.2026 14:22", dt.datetime(2026, 11, 3, 14, 22)),
    ("11/03/2026 14:22:10", dt.datetime(2026, 11, 3, 14, 22, 10)),
    ("1793715725", dt.datetime.fromtimestamp(1793715725, tz=dt.timezone.utc).astimezone(
        dt.timezone(dt.timedelta(hours=5))
    ).replace(tzinfo=None)),
])
def test_parse_datetime_valid(raw, expected):
    assert parse_datetime(raw) == expected


@pytest.mark.parametrize("raw", ["2026-11-03", "31.11.2026 10:00", "2026-13-01 10:00", "12345", "garbage"])
def test_parse_datetime_invalid(raw):
    with pytest.raises(ValueError):
        parse_datetime(raw)


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None),
    ("2026-11-05", dt.date(2026, 11, 5)),
    ("05.11.2026", dt.date(2026, 11, 5)),
    ("11/05/2026", dt.date(2026, 11, 5)),
])
def test_parse_date_valid(raw, expected):
    assert parse_date(raw) == expected


@pytest.mark.parametrize("raw", ["31.11.2026", "2026-11-05 10:00", "invalid"])
def test_parse_date_invalid(raw):
    with pytest.raises(ValueError):
        parse_date(raw)


@pytest.mark.parametrize("raw,expected", [
    (None, None), ("", None), ("1.5", 1.5), ("1,5", 1.5),
    ("2.25 kg", 2.25), ("0.7KG", 0.7), ("1500g", 1.5), ("1234g", 1.234), ("-1.5", -1.5),
])
def test_parse_weight_valid(raw, expected):
    assert parse_weight(raw) == expected


@pytest.mark.parametrize("raw", ["1.5 lb", "abc", "1.2.3 kg"])
def test_parse_weight_invalid(raw):
    with pytest.raises(ValueError):
        parse_weight(raw)


@pytest.mark.parametrize("raw,expected", [
    ("+998 90 123 45 67", "+998901234567"),
    ("90-123-45-67", "+998901234567"),
    ("8 90 123-45-67", "+998901234567"),
    ("n/a", None), ("12345", None), ("999901234567", None),
])
def test_normalize_phone(raw, expected):
    assert normalize_phone(raw) == expected


def test_clean_shipments_dedup_and_precedence():
    carriers = [{"code": "SWF", "name": "Swift", "active": True}, {"code": "BRQ", "name": "Barq", "active": False}]
    cities = {"Tashkent": ["toshkent", "ташкент"], "Samarkand": ["samarqand"]}
    rows = [
        {"shipment_id": "  ", "customer_phone": "", "carrier_code": "SWF", "origin_city": "Tashkent",
         "dest_city": "Samarkand", "created_at": "2026-11-01 10:00", "promised_date": "",
         "weight_kg": "1", "cost": "10", "currency": "usd", "status": "created", "updated_at": "2026-11-01 10:00:00"},
        {"shipment_id": "SF-1", "customer_phone": "90-111-22-33", "carrier_code": "swf", "origin_city": "toshkent",
         "dest_city": "samarqand", "created_at": "2026-11-01 10:00", "promised_date": "2026-11-03",
         "weight_kg": "1000g", "cost": "10", "currency": " usd ", "status": "created", "updated_at": "2026-11-02 10:00:00"},
        {"shipment_id": "SF-1", "customer_phone": "bad", "carrier_code": "brq", "origin_city": "ташкент",
         "dest_city": "Samarkand", "created_at": "2026-11-01 10:00", "promised_date": "",
         "weight_kg": "2 kg", "cost": "25,50", "currency": "usd", "status": "Canceled", "updated_at": "2026-11-02 10:00:00"},
        {"shipment_id": "SF-2", "customer_phone": "", "carrier_code": "SWF", "origin_city": "Tashkent",
         "dest_city": "Samarkand", "created_at": "2026-11-01 10:00", "promised_date": "",
         "weight_kg": "1", "cost": "10", "currency": "USD", "status": "created", "updated_at": "2026-11-01 10:00:00"},
        {"shipment_id": "SF-2", "customer_phone": "", "carrier_code": "ZZZ", "origin_city": "Nowhere",
         "dest_city": "Samarkand", "created_at": "2026-11-01 10:00", "promised_date": "",
         "weight_kg": "1", "cost": "10", "currency": "USD", "status": "bad", "updated_at": "2026-11-02 10:00:00"},
    ]
    clean, rejects = clean_shipments(pd.DataFrame(rows), carriers, cities)
    assert list(clean.columns) == CLEAN_COLUMNS
    assert list(rejects.columns) == REJECT_COLUMNS
    assert len(clean) == 1
    r = clean.to_dict("records")[0]
    assert r["shipment_id"] == "SF-1" and r["customer_phone"] is None and r["carrier_code"] == "BRQ"
    assert r["origin_city"] == "Tashkent" and r["promised_date"] is None and r["weight_kg"] == 2.0
    assert r["cost"] == Decimal("25.50") and r["currency"] == "USD" and r["status"] == "cancelled"
    assert rejects.to_dict("records") == [
        {"row": 1, "shipment_id": "", "reason": "MISSING_ID"},
        {"row": 5, "shipment_id": "SF-2", "reason": "UNKNOWN_CARRIER"},
    ]


def test_read_events_and_delivery_metrics(tmp_path):
    (tmp_path / "2026-11-01.jsonl").write_text("\n".join([
        "",
        json.dumps({"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T10:00:00+03:00"}),
        json.dumps({"event_id": "E2", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-01T00:00:00Z"}),
        json.dumps({"event_id": "E3", "shipment_id": "SF-2", "type": "delivered", "ts": "2026-11-02T12:00:00+05:00"}),
        "{bad json",
        "[1, 2, 3]",
        json.dumps({"event_id": "E4", "shipment_id": "", "type": "delivered", "ts": "2026-11-01T10:00:00Z"}),
        json.dumps({"event_id": "E5", "shipment_id": "SF-1", "type": "delivered", "ts": "not-a-ts"}),
    ]), encoding="utf-8")
    (tmp_path / "2026-11-02.jsonl").write_text(
        json.dumps({"event_id": "E1", "shipment_id": "SF-1", "type": "delivered", "ts": "2026-11-02T10:00:00Z"}) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "ignore.txt").write_text("ignored", encoding="utf-8")

    events, stats = read_events(tmp_path)
    assert stats == {"files": 2, "lines": 8, "bad_lines": 4, "duplicates": 1, "events": 3}

    clean = pd.DataFrame([
        {"shipment_id": "SF-1", "created_at": dt.datetime(2026, 11, 1, 10, 0),
         "promised_date": dt.date(2026, 11, 1), "status": "in_transit"},
        {"shipment_id": "SF-2", "created_at": dt.datetime(2026, 11, 1, 10, 0),
         "promised_date": dt.date(2026, 11, 3), "status": "cancelled"},
    ])
    assert delivery_metrics(clean, events).to_dict("records") == [
        {"shipment_id": "SF-1", "delivered_at": dt.datetime(2026, 11, 1, 12, 0), "transit_hours": 2.0, "on_time": True},
        {"shipment_id": "SF-2", "delivered_at": None, "transit_hours": None, "on_time": None},
    ]


def _mock_resp(status, json_body=None, headers=None, text=""):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.text = text
    r.json.return_value = json_body
    return r


def test_api_client_retries_and_fallback():
    sleeps = []
    client = ApiClient("http://example.test", "secret", timeout=1.5, max_retries=2, backoff=0.5, sleep=sleeps.append)

    with patch("requests.get", side_effect=[
        _mock_resp(429, headers={"Retry-After": "3"}),
        _mock_resp(503),
        _mock_resp(200, {"ok": True}),
    ]) as mock_get:
        assert client.get_json("/ping") == {"ok": True}
        assert sleeps == [3.0, 1.0]
        assert mock_get.call_args.kwargs["headers"] == {"X-API-Key": "secret"}
        assert mock_get.call_args.kwargs["timeout"] == 1.5

    sleeps.clear()
    with patch("requests.get", return_value=_mock_resp(401)) as mock_get:
        with pytest.raises(ApiError) as exc:
            client.get_json("/secret")
        assert exc.value.status == 401 and mock_get.call_count == 1 and sleeps == []

    sleeps.clear()
    with patch("requests.get", side_effect=requests.Timeout("slow")) as mock_get:
        with pytest.raises(ApiError) as exc:
            client.get_json("/slow")
        assert exc.value.status is None and mock_get.call_count == 3 and sleeps == [0.5, 1.0]

    with patch("requests.get") as mock_get:
        assert client.get_rate(dt.date(2026, 11, 5), "USD") == 1.0
        assert mock_get.call_count == 0

    with patch("requests.get", side_effect=[
        _mock_resp(404),
        _mock_resp(200, {"rates": {"UZS": 12780.0}}),
    ]) as mock_get:
        assert client.get_rates(dt.date(2026, 11, 8)) == {"UZS": 12780.0}
        assert client.get_rates(dt.date(2026, 11, 8)) == {"UZS": 12780.0}
        assert mock_get.call_count == 2


def test_api_client_fallback_does_not_chain_past_7_days():
    client = ApiClient("http://example.test", "k", sleep=lambda _: None)

    def fake_get(url, params=None, headers=None, timeout=None):
        return _mock_resp(200, {"rates": {"UZS": 12000.0}}) if params["date"] == "2026-11-01" else _mock_resp(404)

    with patch("requests.get", side_effect=fake_get):
        assert client.get_rates(dt.date(2026, 11, 8)) == {"UZS": 12000.0}
        with pytest.raises(ApiError) as exc:
            client.get_rates(dt.date(2026, 11, 9))
        assert exc.value.status == 404


def test_api_client_pagination():
    client = ApiClient("http://example.test", "k", sleep=lambda _: None)
    with patch("requests.get", side_effect=[
        _mock_resp(200, {"items": [{"id": 1}], "page": 1, "next_page": 2}),
        _mock_resp(200, {"items": [{"id": 2}], "page": 2, "next_page": None}),
    ]):
        assert client.get_all_customers() == [{"id": 1}, {"id": 2}]


def test_carrier_report_excludes_cancelled_and_keeps_empty_carrier():
    carriers = [{"code": "ORZ", "name": "Orzu"}, {"code": "YLD", "name": "Yoldosh"}]
    clean = pd.DataFrame([
        {"shipment_id": "S1", "carrier_code": "ORZ", "status": "delivered",
         "created_at": dt.datetime(2026, 11, 2, 10, 0), "cost": Decimal("100.00"), "currency": "USD"},
        {"shipment_id": "S2", "carrier_code": "ORZ", "status": "cancelled",
         "created_at": dt.datetime(2026, 11, 2, 10, 0), "cost": Decimal("999.00"), "currency": "USD"},
    ])
    metrics = pd.DataFrame([
        {"shipment_id": "S1", "delivered_at": dt.datetime(2026, 11, 3, 10, 0), "transit_hours": 24.0, "on_time": True},
        {"shipment_id": "S2", "delivered_at": None, "transit_hours": None, "on_time": None},
    ])
    rep = carrier_report(clean, metrics, carriers, lambda day, cur: 1.0)
    assert list(rep.columns) == REPORT_COLUMNS
    assert rep.to_dict("records") == [
        {"carrier_code": "ORZ", "carrier_name": "Orzu", "shipments": 1, "delivered": 1,
         "on_time_rate": 1.0, "avg_transit_hours": 24.0, "revenue_usd": 100.0},
        {"carrier_code": "YLD", "carrier_name": "Yoldosh", "shipments": 0, "delivered": 0,
         "on_time_rate": None, "avg_transit_hours": None, "revenue_usd": 0.0},
    ]
