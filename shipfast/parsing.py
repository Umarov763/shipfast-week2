from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

TASHKENT = dt.timezone(dt.timedelta(hours=5))
EMPTY = {"", "-", "n/a", "na", "null", "none"}

_currency_re = re.compile(r"(?:so'm|som|uzs|usd|kzt|\$)", re.IGNORECASE)
_space_re = re.compile(r"[\s\u00a0\u202f\u2009]+")
_epoch_re = re.compile(r"^\d{9,11}$")
_iso_dt_re = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:?\d{2})?$")
_dmy_dt_re = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?$")
_mdy_dt_re = re.compile(r"^(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?$")
_iso_date_re = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_dmy_date_re = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_mdy_date_re = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_weight_re = re.compile(r"^(-?\d+(?:[.,]\d+)?)\s*(kg|g)?$", re.IGNORECASE)
_digits_re = re.compile(r"[^0-9]")


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip().casefold() in EMPTY)


def _strip_thousands(part: str, sep: str) -> str:
    if sep not in part:
        if not part.isdigit():
            raise ValueError(f"bad number: {part!r}")
        return part
    if not re.match(rf"^\d{{1,3}}(?:{re.escape(sep)}\d{{3}})+$", part):
        raise ValueError(f"bad grouping: {part!r}")
    return part.replace(sep, "")


def parse_amount(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"bad amount: {value!r}")
    if isinstance(value, int):
        return Decimal(value).quantize(Decimal("0.01"))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"bad amount: {value!r}")
        q = value.quantize(Decimal("0.01"))
        if q != value:
            raise ValueError(f"too many decimals: {value!r}")
        return Decimal("0.00") if q == 0 else q
    if not isinstance(value, str):
        raise ValueError(f"bad amount type: {type(value).__name__}")
    if _is_empty(value):
        return None

    s = _space_re.sub("", _currency_re.sub("", value))
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    if not s or not re.fullmatch(r"[0-9.,]+", s):
        raise ValueError(f"bad amount: {value!r}")

    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        dec, thou = (".", ",") if s.rfind(".") > s.rfind(",") else (",", ".")
        parts = s.split(dec)
        if len(parts) != 2 or not parts[0] or not re.fullmatch(r"\d{1,2}", parts[1]):
            raise ValueError(f"bad amount: {value!r}")
        num = f"{_strip_thousands(parts[0], thou)}.{parts[1]}"
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        if s.count(sep) > 1:
            num = _strip_thousands(s, sep)
        else:
            left, right = s.split(sep)
            if not left or not right or not left.isdigit() or not right.isdigit():
                raise ValueError(f"bad amount: {value!r}")
            if len(right) in (1, 2):
                num = f"{left}.{right}"
            elif len(right) == 3:
                num = _strip_thousands(s, sep)
            else:
                raise ValueError(f"bad amount: {value!r}")
    else:
        num = s

    try:
        out = Decimal(num).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"bad amount: {value!r}") from exc
    return -out if neg and out != 0 else out


def _tz(raw: str) -> dt.timezone:
    if raw == "Z":
        return dt.timezone.utc
    sign = 1 if raw[0] == "+" else -1
    digits = raw[1:].replace(":", "")
    h, m = int(digits[:2]), int(digits[2:4])
    if h > 23 or m > 59:
        raise ValueError(f"bad tz: {raw!r}")
    return dt.timezone(dt.timedelta(hours=sign * h, minutes=sign * m))


def parse_datetime(value) -> dt.datetime | None:
    if value is None or isinstance(value, str) and _is_empty(value):
        return None
    if isinstance(value, bool):
        raise ValueError(f"bad datetime: {value!r}")
    if isinstance(value, dt.datetime):
        return value.astimezone(TASHKENT).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, int):
        s = str(value)
    elif isinstance(value, str):
        s = value.strip()
    else:
        raise ValueError(f"bad datetime: {value!r}")

    if _epoch_re.fullmatch(s):
        try:
            return dt.datetime.fromtimestamp(int(s), tz=dt.timezone.utc).astimezone(TASHKENT).replace(tzinfo=None)
        except (OSError, OverflowError, ValueError) as exc:
            raise ValueError(f"bad epoch: {value!r}") from exc

    m = _iso_dt_re.fullmatch(s)
    if m:
        y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
        sec = int(m.group(6) or 0)
        us = int(m.group(7)[:6].ljust(6, "0")) if m.group(7) else 0
        tz = _tz(m.group(8)) if m.group(8) else None
        out = dt.datetime(y, mo, d, h, mi, sec, us, tzinfo=tz)
        return out.astimezone(TASHKENT).replace(tzinfo=None) if tz else out

    m = _dmy_dt_re.fullmatch(s)
    if m:
        d, mo, y, h, mi = (int(m.group(i)) for i in range(1, 6))
        return dt.datetime(y, mo, d, h, mi, int(m.group(6) or 0))

    m = _mdy_dt_re.fullmatch(s)
    if m:
        mo, d, y, h, mi = (int(m.group(i)) for i in range(1, 6))
        return dt.datetime(y, mo, d, h, mi, int(m.group(6) or 0))

    raise ValueError(f"bad datetime: {value!r}")


def parse_date(value) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"bad date: {value!r}")
    if _is_empty(value):
        return None

    s = value.strip()
    if m := _iso_date_re.fullmatch(s):
        return dt.date(int(m[1]), int(m[2]), int(m[3]))
    if m := _dmy_date_re.fullmatch(s):
        return dt.date(int(m[3]), int(m[2]), int(m[1]))
    if m := _mdy_date_re.fullmatch(s):
        return dt.date(int(m[3]), int(m[1]), int(m[2]))
    raise ValueError(f"bad date: {value!r}")


def parse_weight(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"bad weight: {value!r}")
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"bad weight: {value!r}") from exc
        if not d.is_finite():
            raise ValueError(f"bad weight: {value!r}")
        return float(d.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
    if not isinstance(value, str):
        raise ValueError(f"bad weight: {value!r}")
    if _is_empty(value):
        return None

    m = _weight_re.fullmatch(value.strip())
    if not m:
        raise ValueError(f"bad weight: {value!r}")
    kg = Decimal(m[1].replace(",", "."))
    if (m[2] or "kg").lower() == "g":
        kg /= Decimal("1000")
    return float(kg.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def normalize_phone(value) -> str | None:
    if value is None:
        return None
    d = _digits_re.sub("", str(value))
    if len(d) == 12 and d.startswith("998"):
        return f"+{d}"
    if len(d) == 9:
        return f"+998{d}"
    if len(d) == 10 and d.startswith("8"):
        return f"+998{d[1:]}"
    return None
