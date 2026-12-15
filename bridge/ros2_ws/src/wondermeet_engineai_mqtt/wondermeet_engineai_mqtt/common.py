"""Small shared helpers for the PM01 telemetry and control nodes.

Paho is imported lazily so protocol/logic unit tests (and ROS build hosts)
do not need it installed.  Tokens are never logged.
"""
from __future__ import annotations

import logging
import os
import pathlib
import socket
from typing import Iterable

logger = logging.getLogger(__name__)

DEFAULT_TOKEN_FILE = pathlib.Path.home() / '.config' / 'wondermeet' / 'engineai_bridge_token'
DEFAULT_TOKEN_ENV_NAMES = (
    'WONDERMEET_ENGINEAI_PM01_BRIDGE_TOKEN',
    'WONDERMEET_ENGINEAI_BRIDGE_TOKEN',
)


def _read_token_file(path: pathlib.Path) -> str:
    try:
        raw = path.read_text(encoding='utf-8')
    except OSError as exc:
        raise RuntimeError(f'无法读取控制桥令牌文件 {path}: {exc.strerror}') from exc
    token = raw.strip()
    if not token:
        raise RuntimeError(f'控制桥令牌文件为空：{path}')
    try:
        mode = path.stat().st_mode & 0o777
    except OSError:
        mode = 0
    if mode & 0o077:
        logger.warning('令牌文件 %s 权限为 %o，建议 chmod 600', path, mode)
    return token


def load_token(
    *,
    token_file: str = '',
    env_names: Iterable[str] = DEFAULT_TOKEN_ENV_NAMES,
    default_file: pathlib.Path = DEFAULT_TOKEN_FILE,
) -> str:
    """Load a bridge token from file or environment.

    Explicit ``token_file`` wins.  Otherwise model-specific then brand-level
    environment variables are tried, then the default 600-permission file.
    """
    if token_file:
        return _read_token_file(pathlib.Path(token_file).expanduser())
    for name in env_names:
        value = os.environ.get(name, '').strip()
        if value:
            return value
    return _read_token_file(default_file)


def create_mqtt_client(client_id: str):
    """Create a paho client using the version-1 callback API.

    paho-mqtt 2.x still supports the version-1 callback signature, which keeps
    this bridge compatible with both 1.x (Ubuntu 22.04) and 2.x installs.
    """
    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise RuntimeError(
            '缺少 paho-mqtt，请安装 python3-paho-mqtt 或 pip install paho-mqtt'
        ) from exc
    kwargs = {'client_id': client_id, 'protocol': mqtt.MQTTv311}
    callback_api = getattr(mqtt, 'CallbackAPIVersion', None)
    if callback_api is not None:
        client = mqtt.Client(callback_api.VERSION1, **kwargs)
    else:
        client = mqtt.Client(**kwargs)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    return client


def detect_source_ip(host: str) -> str:
    """Best-effort local source address toward ``host`` (never sends data)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.5)
            sock.connect((host, 1))
            return sock.getsockname()[0]
    except OSError:
        return ''
