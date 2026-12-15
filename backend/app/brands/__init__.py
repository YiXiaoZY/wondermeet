"""Registry of brand catalogs and read-only telemetry adapters."""

from copy import deepcopy

from . import agibot, booster, engineai, future_dynamics, hightorque, unitree


_BRANDS = (
    unitree.BRAND, hightorque.BRAND, future_dynamics.BRAND,
    booster.BRAND, engineai.BRAND, agibot.BRAND,
)
BRAND_MAP = {brand.catalog['id']: brand for brand in _BRANDS}
_BRAND_ALIASES = {alias: brand.catalog['id'] for brand in _BRANDS for alias in brand.aliases}
_DEVICE_NUMBER_ALIASES = {
    old: new for brand in _BRANDS for old, new in brand.device_number_aliases.items()
}


def catalog():
    return [deepcopy(brand.catalog) for brand in _BRANDS]


def canonical_brand(value):
    key = (value or '').strip().lower()
    return _BRAND_ALIASES.get(key, value)


def canonical_device_number(value):
    return _DEVICE_NUMBER_ALIASES.get(value, value)


def model_key(value):
    """Treat Mini Hi_Plus, Mini Hi+ and mini hi plus as the same model."""
    text = (value or '').replace('_', ' ').replace('+', ' plus ').replace('＋', ' plus ')
    return ' '.join(text.split()).lower()


def schema_for(brand, model):
    adapter = BRAND_MAP.get(canonical_brand(brand))
    if adapter is None:
        return None
    key = model_key(model)
    for family, schema in adapter.families:
        family_key = model_key(family)
        if key == family_key or key.startswith(family_key + ' '):
            return schema
    return None


def adapter_supported(brand, model):
    return schema_for(brand, model) is not None


def clock_skew_tolerance(brand, model):
    """该型号允许的机器人时钟偏差（秒），未登记为 0。"""
    adapter = BRAND_MAP.get(canonical_brand(brand))
    if adapter is None:
        return 0.0
    key = model_key(model)
    for family, seconds in adapter.clock_skew_tolerance.items():
        family_key = model_key(family)
        if key == family_key or key.startswith(family_key + ' '):
            return float(seconds)
    return 0.0


def schema_accepted(brand, model, value):
    expected = schema_for(brand, model)
    if expected is None:
        return False
    adapter = BRAND_MAP[canonical_brand(brand)]
    return value == expected or value in adapter.schema_aliases.get(expected, ())


def snapshot_fields(robot, snapshot, *, live):
    adapter = BRAND_MAP.get(robot['brand'])
    if adapter is None or adapter.snapshot_view is None or robot['source'] != 'real':
        return {}
    if not adapter_supported(robot['brand'], robot['model']):
        return {}
    return adapter.snapshot_view(snapshot, live=live)
