"""Verified, in-memory progress from the ZQ boxing input dispatcher."""

import hashlib
import hmac
import json
import secrets
import threading
from collections import deque

from ..robots.store import RobotNotFound


class ZQComboEvents:
    def __init__(self, robots, credentials, prefix):
        self.robots = robots
        self.credentials = credentials
        self.prefix = prefix.rstrip('/')
        self.lock = threading.Lock()
        self.events = {}

    def __call__(self, topic, raw):
        if len(raw) > 8192 or not topic.endswith('/control/events'):
            return False
        number = topic[len(self.prefix) + 1:].split('/')[0]
        if topic != f'{self.prefix}/{number}/control/events':
            return False
        try:
            robot = self.robots.get_by_number(number)
        except RobotNotFound:
            return False
        if robot['brand'] != 'engineai' or robot['model'].upper() != 'ZQ':
            return False
        envelope = json.loads(raw)
        payload, signature = envelope['payload'], envelope['signature']
        if not isinstance(payload, str) or not isinstance(signature, str):
            raise ValueError('Invalid combo event envelope')
        expected = hmac.new(self.credentials.token_for('engineai', 'ZQ').encode(),
                            payload.encode(), hashlib.sha256).hexdigest()
        if not secrets.compare_digest(signature, expected):
            raise ValueError('Invalid combo event signature')
        event = json.loads(payload)
        if (event.get('device_number') != number or
                event.get('action_id') not in {f'boxing-combo-{n}' for n in range(1, 5)} or
                event.get('phase') not in {'pending', 'running', 'step_dispatching',
                                           'inputs_sent', 'failed', 'cancelled', 'rejected'}):
            raise ValueError('Invalid combo event')
        with self.lock:
            self.events.setdefault(number, deque(maxlen=30)).append(event)
        return True

    def status(self, robot_id):
        robot = self.robots.get(robot_id)
        if robot['brand'] != 'engineai' or robot['model'].upper() != 'ZQ':
            raise ValueError('Combo progress is only available for ZQ')
        with self.lock:
            events = list(self.events.get(robot['number'], ()))
        return {'current': events[-1] if events else None, 'events': events}
