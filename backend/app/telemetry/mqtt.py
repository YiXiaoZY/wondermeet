import hashlib
import hmac
import json
import secrets

from ..brands import canonical_device_number, schema_accepted
from ..common import private_ipv4
from ..robots.store import RobotStore
from .credentials import BridgeCredentials
from ..snapshots import Snapshot


class MQTTIngest:
    def __init__(self, robots: RobotStore, credentials: BridgeCredentials, prefix: str):
        self.robots = robots
        self.credentials = credentials
        self.prefix = prefix.rstrip('/')

    def __call__(self, topic: str, raw: bytes) -> bool:
        if len(raw) > 65536:
            raise ValueError('MQTT message too large')
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise ValueError('Invalid signed envelope')
        payload, signature = envelope.get('payload'), envelope.get('signature')
        if not isinstance(payload, str) or not isinstance(signature, str):
            raise ValueError('Missing signature')
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError('Invalid robot payload')
        brand, model = data.get('brand'), data.get('model')
        if not any(
            secrets.compare_digest(signature, hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest())
            for token in self.credentials.tokens_for(brand, model)
        ):
            raise ValueError('Invalid signature')
        if not schema_accepted(brand, model, data.get('schema')):
            raise ValueError('Invalid robot schema')
        number = data.get('device_number')
        if not isinstance(number, str) or topic != f'{self.prefix}/{number}/state':
            raise ValueError('MQTT topic identity mismatch')
        snapshot = Snapshot.model_validate(data.get('state'))
        return self.robots.save_mqtt_snapshot(
            canonical_device_number(number), snapshot, private_ipv4(data.get('source_ip'))
        )
