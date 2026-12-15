import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timezone

from ..brands import canonical_device_number, clock_skew_tolerance, schema_accepted
from ..common import private_ipv4
from ..robots.store import RobotStore
from .credentials import BridgeCredentials
from ..snapshots import Snapshot

logger = logging.getLogger(__name__)

# 与 Snapshot.observed_at 校验一致：最多晚到 30 s、超前 15 s。
NORMAL_MAX_AGE = 30.0
NORMAL_MAX_LEAD = 15.0


class MQTTIngest:
    def __init__(self, robots: RobotStore, credentials: BridgeCredentials, prefix: str,
                 clock=time.time):
        self.robots = robots
        self.credentials = credentials
        self.prefix = prefix.rstrip('/')
        self.clock = clock
        # 设备号 -> 最近一次经时钟补偿入库的原始 observed_at 时间戳（防重放）。
        self._compensated: dict[str, float] = {}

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
        number = canonical_device_number(number)
        state = data.get('state')
        if not self._compensate_clock(number, brand, model, state):
            return False
        snapshot = Snapshot.model_validate(state)
        return self.robots.save_mqtt_snapshot(number, snapshot, private_ipv4(data.get('source_ip')))

    def _compensate_clock(self, number, brand, model, state) -> bool:
        """时钟偏差在型号容忍范围内时，把 observed_at 改为平台接收时间。

        返回 False 表示这是重放或乱序的补偿报文，应丢弃（与重复报文同样处理）。
        其余情况（无需补偿、无法解析、超出容忍）原样交给 Snapshot 校验。
        """
        tolerance = clock_skew_tolerance(brand, model)
        if tolerance <= 0 or not isinstance(state, dict):
            return True
        raw = state.get('observed_at')
        if not isinstance(raw, str):
            return True
        try:
            observed = datetime.fromisoformat(raw)
        except ValueError:
            return True
        if observed.tzinfo is None:
            return True
        now = self.clock()
        skew = observed.timestamp() - now
        if -NORMAL_MAX_AGE <= skew <= NORMAL_MAX_LEAD or abs(skew) > tolerance:
            return True
        stamp = observed.timestamp()
        last = self._compensated.get(number)
        if last is not None and stamp <= last:
            return False
        if last is None:
            logger.warning('%s 时钟偏差 %+.1f s，在 %s %s 容忍范围内，按接收时间入库',
                           number, skew, brand, model)
        self._compensated[number] = stamp
        state['observed_at'] = datetime.fromtimestamp(now, timezone.utc).isoformat()
        return True
