"""Resolve registrable domains using the bundled public suffix list."""

from urllib.parse import urlsplit

import tldextract

_EXTRACT = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


def registrable_domain(url_or_host: str) -> str:
    source = url_or_host if "://" in url_or_host else "//" + url_or_host
    try:
        host = urlsplit(source).hostname
        ascii_host = (host or "").rstrip(".").encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        return ""
    return _EXTRACT(ascii_host).top_domain_under_public_suffix
