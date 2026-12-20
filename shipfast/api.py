from __future__ import annotations

import datetime as dt
import time

import requests

RETRYABLE = {429, 500, 502, 503, 504}


class ApiError(Exception):
    def __init__(self, status, message=""):
        super().__init__(f"API error {status}: {message}")
        self.status = status


class ApiClient:
    def __init__(self, base_url, api_key, timeout=2.0, max_retries=4, backoff=0.5, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self.sleep = sleep
        self._rates = {}
        self._resolved = {}
        self._missing = set()

    def _wait_time(self, resp, attempt: int) -> float:
        ra = resp.headers.get("Retry-After") if resp is not None else None
        if ra is not None:
            try:
                return float(ra)
            except ValueError:
                pass
        return self.backoff * (2 ** attempt)

    def get_json(self, path, params=None):
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {"X-API-Key": self.api_key}
        last_status, last_msg = None, ""

        for attempt in range(self.max_retries + 1):
            try:
                resp = requests.get(url, params=params, headers=headers, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_status, last_msg = None, str(exc)
                if attempt < self.max_retries:
                    self.sleep(self.backoff * (2 ** attempt))
                continue

            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in RETRYABLE:
                last_status, last_msg = resp.status_code, getattr(resp, "text", "")
                if attempt < self.max_retries:
                    self.sleep(self._wait_time(resp, attempt))
                continue
            raise ApiError(resp.status_code, getattr(resp, "text", ""))

        raise ApiError(last_status, last_msg)

    def get_rates(self, day: dt.date) -> dict:
        if isinstance(day, dt.datetime):
            day = day.date()
        if day in self._rates:
            return self._rates[day]

        for back in range(8):
            target = day - dt.timedelta(days=back)
            if target in self._missing:
                continue
            if target in self._rates:
                src = self._resolved[target]
                if (day - src).days <= 7:
                    self._rates[day] = self._rates[target]
                    self._resolved[day] = src
                    return self._rates[day]
                break
            try:
                rates = self.get_json("/rates", params={"date": target.isoformat()})["rates"]
            except ApiError as exc:
                if exc.status == 404:
                    self._missing.add(target)
                    continue
                raise
            self._rates[target] = self._rates[day] = rates
            self._resolved[target] = self._resolved[day] = target
            return rates

        raise ApiError(404, f"no rates within 7 days of {day.isoformat()}")

    def get_rate(self, day: dt.date, currency: str) -> float:
        code = currency.strip().upper()
        if code == "USD":
            return 1.0
        rates = self.get_rates(day.date() if isinstance(day, dt.datetime) else day)
        return float(rates[code])

    def get_all_customers(self) -> list:
        out, page = [], 1
        while page is not None:
            data = self.get_json("/customers", params={"page": page})
            out.extend(data.get("items", []))
            page = data.get("next_page")
        return out
