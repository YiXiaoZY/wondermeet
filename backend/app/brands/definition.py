from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Brand:
    catalog: dict
    families: tuple[tuple[str, str], ...] = ()
    adapter_labels: tuple[str, str] | None = None
    token_variable: str | None = None
    legacy_token_variables: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    schema_aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    device_number_aliases: dict[str, str] = field(default_factory=dict)
    snapshot_view: Callable[..., dict] | None = None
    # 型号 -> 允许的机器人时钟偏差（秒）。超出平台常规窗口（早 30 s / 晚 15 s）但在此范围内的
    # 遥测按平台接收时间入库。只给时钟由厂商软件管理、平台无法校准的型号登记。
    clock_skew_tolerance: dict[str, float] = field(default_factory=dict)
