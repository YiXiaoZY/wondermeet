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
