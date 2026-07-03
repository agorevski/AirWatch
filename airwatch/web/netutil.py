"""Network helpers for binding the map UI to a specific (e.g. tailnet) interface."""

from __future__ import annotations

import logging
import socket
import struct

try:  # Linux-only; absent on Windows/macOS.
    import fcntl
except ImportError:  # pragma: no cover - non-Linux fallback
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger("airwatch.web")

# ioctl request code to read an interface's IPv4 address (Linux SIOCGIFADDR).
_SIOCGIFADDR = 0x8915

# Sentinels that mean "bind only the Tailscale tailnet interface".
_TAILNET_SENTINELS = {"tailscale", "tailnet"}


def interface_ipv4(ifname: str) -> str | None:
    """Return the IPv4 address bound to ``ifname``, or ``None`` if unavailable."""
    if fcntl is None or not ifname:
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        packed = struct.pack("256s", ifname.encode("utf-8")[:15])
        info = fcntl.ioctl(sock.fileno(), _SIOCGIFADDR, packed)
        return socket.inet_ntoa(info[20:24])
    except OSError:
        return None
    finally:
        sock.close()


def resolve_bind_host(host: str, interface: str = "tailscale0") -> str:
    """Resolve a config ``host`` to a concrete bind address.

    The sentinel ``tailscale``/``tailnet`` resolves to ``interface``'s IPv4 address so
    the UI is exposed only on the tailnet. If the interface is missing, fall back to
    ``0.0.0.0`` (all interfaces) and warn, so the server still starts.
    """
    if (host or "").strip().lower() in _TAILNET_SENTINELS:
        ip = interface_ipv4(interface)
        if ip:
            return ip
        logger.warning(
            "tailnet interface %r not found; binding 0.0.0.0 instead", interface
        )
        return "0.0.0.0"
    return host
