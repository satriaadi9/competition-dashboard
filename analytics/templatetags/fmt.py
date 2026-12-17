import datetime as dt
from urllib.parse import urlsplit

from django import template
from django.utils.html import format_html

register = template.Library()


@register.filter
def short(text):
    """Drop the words that every value repeats: 'External National' -> 'National'."""
    text = str(text or "")
    return text.removeprefix("External ").removesuffix(" Lomba/Kompetisi")


@register.filter
def breakable(email):
    """Let a long email wrap after the @."""
    name, at, host = str(email).partition("@")
    return format_html("{}{}<wbr>{}", name, at, host)


@register.filter
def pct(value):
    return "–" if value is None else f"{value:.0f}%"


@register.filter
def signed(value):
    if value is None:
        return "–"
    number = round(value)
    return "0%" if number == 0 else f"{number:+d}%".replace("-", "−")


@register.filter
def day(value):
    return f"{value.day} {value:%b %Y}" if isinstance(value, dt.date) else "–"


@register.filter
def get(mapping, key):
    return mapping.get(key) if hasattr(mapping, "get") else None


@register.simple_tag
def link(url, text):
    """Only real web addresses become links; anything else in the file is shown as text."""
    url = (url or "").strip()
    if not url:
        return "–"
    try:
        safe = urlsplit(url).scheme in ("http", "https")
    except ValueError:
        safe = False
    if not safe:
        return url
    return format_html('<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>', url, text)


@register.filter
def rp(value):
    """1500000 -> Rp 1.500.000"""
    return "–" if value is None else f"Rp {round(value):,}".replace(",", ".")


@register.filter
def million(value):
    """1540000 -> 1.5, for estimates that should not look exact."""
    return "–" if value is None else f"{value / 1_000_000:.1f}"
