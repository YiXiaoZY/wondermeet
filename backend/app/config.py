import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


ROOT = Path(__file__).resolve().parents[2]


def _truthy(value) -> bool:
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _bounded_int(value, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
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
        )
