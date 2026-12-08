import json
import time
from datetime import datetime, timezone

from ..brands import BRAND_MAP, adapter_supported, snapshot_fields
from ..control.capabilities import capabilities_for
from ..g1_control.capabilities import is_g1_control_target


def robot_view(row, *, mqtt_enabled, control_enabled=False):
    result = dict(row)
    snapshot = json.loads(result.pop('snapshot') or '{}')
    received = result.pop('last_received')
    age = max(0, time.time() - received) if received else None
    if received:
        try:
            observed = snapshot['observed_at']
            age = max(age, time.time() - datetime.fromisoformat(observed.replace('Z', '+00:00')).timestamp())
        except (KeyError, ValueError):
            age = 999
    supported = adapter_supported(result['brand'], result['model'])
    status = ('offline' if age > 15 else 'stale' if age > 5 else 'online') if age is not None else 'pending'
    result.update(snapshot)
    result['connection_status'] = status
    result['health_status'] = snapshot.get('health_status', 'unknown') if status == 'online' else 'unknown'
    result['battery_percent'] = snapshot.get('battery_percent')
    result['operating_state'] = snapshot.get('operating_state', 'unknown')
    result.update(snapshot_fields(row, snapshot, live=True))
    result['faults'] = snapshot.get('faults', [])
    result['observed_at'] = snapshot.get('observed_at')
    result['last_received_at'] = datetime.fromtimestamp(received, timezone.utc).isoformat() if received else None
    result['adapter_supported'] = supported
    capabilities = capabilities_for(result['brand'], result['model'])
    result['control_supported'] = bool(
        (capabilities and capabilities['supported']) or is_g1_control_target(result)
    )
    result['control_enabled'] = bool(control_enabled)
    brand = BRAND_MAP.get(result['brand'])
    adapters = brand.adapter_labels if supported and brand else None
    if adapters:
        result['adapter'] = adapters[0] if mqtt_enabled else adapters[1]
    else:
        result['adapter'] = '品牌接口待接入'
    return result
