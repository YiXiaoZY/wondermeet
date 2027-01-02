import math
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_GO2RTC_BIN = ROOT / 'tools' / 'go2rtc' / ('go2rtc.exe' if sys.platform == 'win32' else 'go2rtc')
DAHUA_SUB_PATH = '/cam/realmonitor?channel=1&subtype=1'
DAHUA_MAIN_PATH = '/cam/realmonitor?channel=1&subtype=0'


def _truthy(value) -> bool:
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _bounded_int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _bounded_float(value, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    if not math.isfinite(number):
        number = default
    return max(low, min(high, number))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = ROOT / 'backend' / 'data'
    frontend_dir: Path = ROOT / 'frontend' / 'dist'
    mqtt_host: str = ''
    mqtt_port: str = '1883'
    mqtt_prefix: str = 'wondermeet/robot'
    mqtt_transport: str = 'python'
    poll: bool = True
    allowed_origins: tuple[str, ...] = ()
    bridge_env: Mapping[str, str] = field(default_factory=dict, repr=False)
    control_enabled: bool = True
    control_lease_seconds: int = 15
    # Band USB radio (CH340) serial port on this machine; empty = detect automatically.
    band_port: str = ''
    # Group commands are executed by every robot at the same wall-clock instant,
    # leaving enough lead time for WiFi/MQTT delivery jitter. Single-robot
    # commands stay immediate.
    group_execute_lead_seconds: float = 0.8
    # Venue cameras via go2rtc. go2rtc_bin=None disables the gateway (tests default).
    go2rtc_bin: Path | None = None
    go2rtc_api: str = '127.0.0.1:1984'
    webrtc_port: int = 8555
    camera_user: str = 'admin'
    camera_password: str = field(default='', repr=False)
    camera_sub_path: str = DAHUA_SUB_PATH
    camera_main_path: str = DAHUA_MAIN_PATH
    # Hikvision NVR (ISAPI, read-only): channel status, disks, JPEG snapshots.
    nvr_host: str = ''
    nvr_port: int = 80
    nvr_user: str = 'admin'
    nvr_password: str = field(default='', repr=False)
    # Shared secret of the amplifier playback agent; empty disables the music player.
    music_token: str = field(default='', repr=False)

    @property
    def mqtt_enabled(self) -> bool:
        return bool(self.mqtt_host)

    @classmethod
    def from_env(cls):
        return cls(
            data_dir=Path(os.environ.get('WONDERMEET_DATA_DIR', ROOT / 'backend' / 'data')),
            mqtt_host=os.environ.get('WONDERMEET_MQTT_HOST', '').strip(),
            mqtt_port=os.environ.get('WONDERMEET_MQTT_PORT', '1883'),
            mqtt_prefix=os.environ.get('WONDERMEET_MQTT_TOPIC_PREFIX', 'wondermeet/robot'),
            mqtt_transport=os.environ.get('WONDERMEET_MQTT_TRANSPORT', 'python'),
            poll=os.environ.get('WONDERMEET_POLL', '1') == '1',
            allowed_origins=tuple(
                origin.strip() for origin in os.environ.get('WONDERMEET_ALLOWED_ORIGINS', '').split(',')
                if origin.strip()
            ),
            bridge_env={
                key: value for key, value in os.environ.items()
                if key.startswith('WONDERMEET_') and key.endswith('_BRIDGE_TOKEN')
            },
            control_enabled=_truthy(os.environ.get('WONDERMEET_CONTROL_ENABLED', '1')),
            control_lease_seconds=_bounded_int(
                os.environ.get('WONDERMEET_CONTROL_LEASE_SECONDS'), 15, 5, 120
            ),
            band_port=os.environ.get('WONDERMEET_BAND_PORT', '').strip(),
            group_execute_lead_seconds=_bounded_float(
                os.environ.get('WONDERMEET_GROUP_EXECUTE_LEAD_SECONDS'), 0.8, 0.05, 3.0
            ),
            go2rtc_bin=(
                None if os.environ.get('WONDERMEET_GO2RTC_BIN', '').strip() == '0'
                else Path(os.environ.get('WONDERMEET_GO2RTC_BIN', '').strip() or DEFAULT_GO2RTC_BIN)
            ),
            webrtc_port=_bounded_int(os.environ.get('WONDERMEET_WEBRTC_PORT'), 8555, 1024, 65535),
            camera_user=os.environ.get('WONDERMEET_CAMERA_USER', 'admin').strip() or 'admin',
            camera_password=os.environ.get('WONDERMEET_CAMERA_PASSWORD', ''),
            camera_sub_path=os.environ.get('WONDERMEET_CAMERA_SUB_PATH', '').strip() or DAHUA_SUB_PATH,
            camera_main_path=os.environ.get('WONDERMEET_CAMERA_MAIN_PATH', '').strip() or DAHUA_MAIN_PATH,
            nvr_host=os.environ.get('WONDERMEET_NVR_HOST', '').strip(),
            nvr_port=_bounded_int(os.environ.get('WONDERMEET_NVR_PORT'), 80, 1, 65535),
            nvr_user=os.environ.get('WONDERMEET_NVR_USER', 'admin').strip() or 'admin',
            nvr_password=os.environ.get('WONDERMEET_NVR_PASSWORD', ''),
            music_token=os.environ.get('WONDERMEET_MUSIC_TOKEN', '').strip(),
        )
