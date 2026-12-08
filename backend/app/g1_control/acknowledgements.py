"""Verify and retain recent G1 control acknowledgements in memory only."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable

from ..telemetry.credentials import BridgeCredentials
from .capabilities import DEVICE_NUMBER
from .models import AckBody


class G1AckStore:
    def __init__(
        self,
        credentials: BridgeCredentials,
        prefix: str,
        *,
        clock: Callable[[], float] = time.time,
        max_entries: int = 256,
        ttl_seconds: float = 600,
    ):
        self.credentials = credentials
        self.prefix = prefix.rstrip('/')
        self.clock = clock
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.lock = threading.Lock()
        self.entries: dict[tuple[str, int], tuple[float, dict]] = {}
        self.order: deque[tuple[str, int]] = deque()

    @property
    def topic(self) -> str:
        return f'{self.prefix}/{DEVICE_NUMBER}/control/ack'

    def ingest(self, topic: str, raw: bytes) -> bool:
        if topic != self.topic:
            raise ValueError('G1 ACK topic identity mismatch')
        if not raw or len(raw) > 65536:
            raise ValueError('Invalid G1 ACK message size')
        envelope = json.loads(raw)
        if not isinstance(envelope, dict):
            raise ValueError('Invalid signed G1 ACK envelope')
        payload, signature = envelope.get('payload'), envelope.get('signature')
        if not isinstance(payload, str) or not isinstance(signature, str):
            raise ValueError('Missing G1 ACK signature')
        token = self.credentials.token_for('unitree', 'G1')
        expected = hmac.new(token.encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError('Invalid G1 ACK signature')
        body = json.loads(payload)
        if not isinstance(body, dict) or (
            body.get('schema') != 'wondermeet.control.ack.v1'
            or body.get('brand') != 'unitree'
            or body.get('model') != 'G1'
            or body.get('device_number') != DEVICE_NUMBER
        ):
            raise ValueError('Invalid G1 ACK identity or schema')
        ack = AckBody.model_validate(body.get('ack'))
        processed = datetime.fromisoformat(ack.processed_at.replace('Z', '+00:00'))
        if processed.tzinfo is None:
            raise ValueError('G1 ACK processed_at must include a timezone')
        record = ack.model_dump(mode='json', exclude_none=True)
        record['received_at'] = datetime.now().astimezone().isoformat()
        key = (ack.session_id, ack.sequence)
        with self.lock:
            self._prune_locked()
            if key not in self.entries:
                self.order.append(key)
            self.entries[key] = (self.clock(), record)
            self._trim_locked()
        return True

    def get(self, session_id: str, sequence: int) -> dict | None:
        with self.lock:
            self._prune_locked()
            entry = self.entries.get((session_id, sequence))
            return None if entry is None else dict(entry[1])

    def _prune_locked(self):
        cutoff = self.clock() - self.ttl_seconds
        while self.order:
            key = self.order[0]
            entry = self.entries.get(key)
            if entry is not None and entry[0] >= cutoff:
                break
            self.order.popleft()
            self.entries.pop(key, None)

    def _trim_locked(self):
        while len(self.order) > self.max_entries:
            self.entries.pop(self.order.popleft(), None)
