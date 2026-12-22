"""Read the proxy list from environment variables.

The defaults point at IPRoyal datacenter proxies. Datacenter proxies are
bought per IP, and the dashboard's Formatted Proxy List gives each IP its own
host and port (HTTP 12323, SOCKS5 12324 in IPRoyal's examples). There's no
gateway that picks the IP for you, so the tracker rotates across the list in
code (see ``proxy_pool.py``). Docs:
https://docs.iproyal.com/proxies/datacenter/using-proxy-strings

- IPROYAL_DATACENTER_PROXIES: the list, comma-separated, or a path to a file
  with one proxy per line (default: proxies.txt).
- IPROYAL_USERNAME / IPROYAL_PASSWORD: filled in for entries that come
  without credentials (host:port). The dashboard can set one username and
  password for every proxy in an order. Leave both empty if you whitelisted
  your own IP in the dashboard; then no credentials are sent.
- PROXY_URL: any other proxy. It overrides every IPROYAL_* setting.
"""

from __future__ import annotations

import os
import re
from typing import Iterable, List, Mapping, Optional, Union
from urllib.parse import quote, unquote, urlsplit

DEFAULT_LIST_PATH = "proxies.txt"

# Characters that stay readable in the URL's username and password.
_SAFE_CHARS = "-_.~"

_ENTRY_HELP = "use host:port, host:port:user:pass, user:pass@host:port or a full proxy URL"


class ProxyConfigError(ValueError):
    """Raised when the proxy settings are missing or invalid."""


def _get(env: Mapping[str, str], key: str) -> Optional[str]:
    value = env.get(key, "").strip()
    return value or None


def _check_port(port: str, entry: str) -> None:
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        raise ProxyConfigError(f"proxy {redact_entry(entry)!r} has no valid port")


def redact_entry(entry: str) -> str:
    """A proxy list entry with anything after host:port hidden, for error messages."""
    if "://" in entry or "@" in entry:
        return redact(entry if "://" in entry else f"http://{entry}")
    fields = entry.split(":")
    return ":".join(fields[:2]) + (":***" if len(fields) > 2 else "")


def _with_credentials(scheme: str, host: str, port: str, username: Optional[str], password: Optional[str]) -> str:
    if username:
        user = quote(username, safe=_SAFE_CHARS)
        secret = quote(password or "", safe=_SAFE_CHARS)
        return f"{scheme}://{user}:{secret}@{host}:{port}"
    return f"{scheme}://{host}:{port}"


def parse_proxy_entry(
    entry: str,
    scheme: str = "http",
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> str:
    """Turn one line of a proxy list into a proxy URL.

    Accepted forms (the dashboard lets you pick the list format):

    - ``http://user:pass@203.0.113.10:12323`` or ``socks5://...`` (kept as is)
    - ``user:pass@203.0.113.10:12323``
    - ``203.0.113.10:12323:user:pass`` (host, port, username, password)
    - ``user:pass:203.0.113.10:12323`` (username, password, host, port)
    - ``203.0.113.10:12323`` (host and port only)

    ``username`` and ``password`` fill in credentials for host:port entries.
    Without them, a host:port entry connects with no credentials, which is
    what a whitelisted IP needs.
    """
    entry = entry.strip()
    if not entry:
        raise ProxyConfigError("empty proxy entry")
    if "://" in entry:
        parts = urlsplit(entry)
        try:
            port = parts.port
        except ValueError:
            port = None
        if parts.scheme not in ("http", "https", "socks5", "socks5h") or not parts.hostname or not port:
            raise ProxyConfigError(f"can't read proxy {redact_entry(entry)!r}: {_ENTRY_HELP}")
        return entry

    tail = entry.rpartition("@")[2]
    if "@" in entry and re.fullmatch(r"[A-Za-z0-9.-]+:\d+", tail):
        creds, _, _ = entry.rpartition("@")
        user, _, secret = creds.partition(":")
        host, port = tail.split(":")
        _check_port(port, entry)
        return _with_credentials(scheme, host, port, user, secret)

    fields = entry.split(":")
    if len(fields) == 2:
        host, port = fields
        _check_port(port, entry)
        return _with_credentials(scheme, host, port, username, password)
    if len(fields) >= 4:
        if "." in fields[0] and fields[1].isdigit():
            host, port, user = fields[0], fields[1], fields[2]
            secret = ":".join(fields[3:])
        elif "." in fields[-2] and fields[-1].isdigit():
            user, host, port = fields[0], fields[-2], fields[-1]
            secret = ":".join(fields[1:-2])
        else:
            raise ProxyConfigError(f"can't read proxy {redact_entry(entry)!r}: {_ENTRY_HELP}")
        _check_port(port, entry)
        return _with_credentials(scheme, host, port, user, secret)
    raise ProxyConfigError(f"can't read proxy {redact_entry(entry)!r}: {_ENTRY_HELP}")


def parse_proxy_list(
    value: Union[str, Iterable[str]],
    scheme: str = "http",
    username: Optional[str] = None,
    password: Optional[str] = None,
) -> List[str]:
    """Parse a proxy list: comma- or newline-separated text, or a list of entries.

    Blank lines and lines starting with # are skipped. Duplicates are dropped.
    """
    if scheme not in ("http", "socks5"):
        raise ProxyConfigError("scheme must be 'http' or 'socks5'")
    if isinstance(value, str):
        entries = []
        for line in value.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                entries.extend(part for part in re.split(r"[,\s]+", line) if part)
    else:
        entries = [item.strip() for item in value if item.strip()]
    proxies = [parse_proxy_entry(entry, scheme, username, password) for entry in entries]
    return list(dict.fromkeys(proxies))


def _looks_like_path(value: str) -> bool:
    return "," not in value and (value.endswith(".txt") or os.sep in value or "/" in value) and "://" not in value


def proxies_from_env(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """The proxy URLs the tracker rotates across.

    PROXY_URL wins if it's set (a list of one). Otherwise the IPRoyal
    datacenter list from IPROYAL_DATACENTER_PROXIES, or proxies.txt.
    """
    env = os.environ if env is None else env
    proxy_url = _get(env, "PROXY_URL")
    if proxy_url:
        return [parse_proxy_entry(proxy_url)]

    value = _get(env, "IPROYAL_DATACENTER_PROXIES") or DEFAULT_LIST_PATH
    if os.path.isfile(value):
        with open(value, encoding="utf-8") as handle:
            text = handle.read()
    elif _looks_like_path(value):
        raise ProxyConfigError(
            f"No proxy list at {value!r}. Copy proxies.example.txt to proxies.txt and paste the "
            "Formatted Proxy List from your IPRoyal dashboard, or set PROXY_URL to use another proxy."
        )
    else:
        text = value

    scheme = _get(env, "IPROYAL_DATACENTER_SCHEME") or "http"
    proxies = parse_proxy_list(
        text,
        scheme=scheme,
        username=_get(env, "IPROYAL_USERNAME"),
        password=_get(env, "IPROYAL_PASSWORD"),
    )
    if not proxies:
        raise ProxyConfigError("The proxy list is empty. Add one proxy per line, or set PROXY_URL.")
    return proxies


def redact(proxy_url: str) -> str:
    """Return the proxy URL with the password replaced by ***, for printing."""
    parts = urlsplit(proxy_url)
    if parts.password is None:
        return proxy_url
    host = parts.netloc.rpartition("@")[2]
    return parts._replace(netloc=f"{unquote(parts.username or '')}:***@{host}").geturl()


def proxy_label(proxy_url: str) -> str:
    """host:port of a proxy URL, for log lines and the database (no credentials)."""
    parts = urlsplit(proxy_url)
    return f"{parts.hostname}:{parts.port}" if parts.port else str(parts.hostname)


def load_dotenv_if_present() -> None:
    """Load a .env file from the current directory if python-dotenv is installed."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv()
