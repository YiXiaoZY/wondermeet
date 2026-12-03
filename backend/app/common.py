import ipaddress
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def private_ipv4(value):
    """Normalize a trusted-LAN IPv4 address, or return None.

    Used both for the user-entered device address and for the address a sender
    reports about itself, so the two rules can never drift apart.
    """
    try:
        addr = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None
    if addr.version != 4 or not addr.is_private or addr.is_loopback or addr.is_multicast or addr.is_unspecified or addr.is_link_local:
        return None
    return str(addr)


def validate_lan_ip(value: str) -> str:
    normalized = private_ipv4(value)
    if normalized is None:
        raise ValueError('请输入局域网 IPv4 地址，例如 192.168.1.120')
    return normalized
