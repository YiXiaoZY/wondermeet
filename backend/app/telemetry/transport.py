"""MQTT transports managed by the application lifespan."""
from __future__ import annotations

import logging
import json
import os
import secrets
import signal
import subprocess
import threading

import paho.mqtt.client as mqtt

from ..config import ROOT

logger = logging.getLogger(__name__)


class MQTTSubscriber:
    def __init__(self, host, port, prefix, handler, event_handler=None):
        if not host or not 1 <= port <= 65535 or not prefix or any(c in prefix for c in '+#'):
            raise ValueError('Invalid MQTT host, port or topic prefix')
        self.host, self.port, self.prefix = host, port, prefix.rstrip('/')
        self.handler = handler
        self.event_handler = event_handler
        self.lock = threading.Lock()
        self.state = {'enabled': True, 'connected': False, 'subscribed': False, 'accepted': 0, 'rejected': 0}
        self.stopping = False
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f'wondermeet-api-{os.getpid()}-{secrets.token_hex(4)}')
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = self.on_subscribe
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.client.reconnect_delay_set(min_delay=1, max_delay=30)

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()
        logger.info('MQTT starting: %s:%s, topic %s/+/state', self.host, self.port, self.prefix)

    def stop(self):
        self.stopping = True
        self.client.disconnect()
        self.client.loop_stop()
        with self.lock:
            self.state.update(connected=False, subscribed=False)

    def status(self):
        with self.lock:
            return dict(self.state)

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            logger.warning('MQTT connection refused: %s', reason_code)
            return
        with self.lock:
            self.state.update(connected=True, subscribed=False)
        client.subscribe(f'{self.prefix}/+/state', qos=1)
        if self.event_handler is not None:
            client.subscribe(f'{self.prefix}/+/control/events', qos=1)

    def on_subscribe(self, client, userdata, mid, reason_codes, properties):
        with self.lock:
            self.state['subscribed'] = bool(reason_codes) and all(not c.is_failure for c in reason_codes)

    def on_disconnect(self, client, userdata, flags, reason_code, properties):
        with self.lock:
            self.state.update(connected=False, subscribed=False)
        if not self.stopping:
            logger.warning('MQTT disconnected; automatic reconnect enabled')

    def on_message(self, client, userdata, message):
        try:
            handler = self.event_handler if message.topic.endswith('/control/events') else self.handler
            accepted = handler(message.topic, message.payload)
            with self.lock:
                if accepted:
                    self.state['accepted'] += 1
        except Exception as exc:
            with self.lock:
                self.state['rejected'] += 1
                count = self.state['rejected']
            if count <= 3 or count % 100 == 0:
                # Log the reason only; never payloads, signatures or credentials.
                logger.warning('Rejected MQTT telemetry (%s: %s); count=%s',
                               type(exc).__name__, str(exc)[:200], count)


class CppMQTTSubscriber:
    """Supervise C++ ROS2 MQTT transport; validate/store messages in the API."""
    def __init__(self, host, port, prefix, handler):
        self.host, self.port, self.prefix, self.handler = host, port, prefix, handler
        self.lock = threading.Lock()
        self.state = {'enabled': True, 'transport': 'cpp_ros2', 'connected': False,
                      'subscribed': False, 'accepted': 0, 'rejected': 0}
        self.stopped = threading.Event()
        self.process = None
        self.thread = None
        self.root = ROOT / 'bridge' / 'ros2_ws'

    def start(self):
        executable = self.root / 'install/wondermeet_g1_mqtt/lib/wondermeet_g1_mqtt/mqtt_receiver_node'
        if not executable.is_file():
            raise RuntimeError('C++ MQTT receiver is not built; build bridge/ros2_ws first')
        self.thread = threading.Thread(target=self.run, name='mqtt-cpp-supervisor', daemon=True)
        self.thread.start()

    def run(self):
        env = dict(os.environ, WONDERMEET_MQTT_HOST=self.host,
                   WONDERMEET_MQTT_PORT=str(self.port), WONDERMEET_MQTT_TOPIC_PREFIX=self.prefix)
        while not self.stopped.is_set():
            with self.lock:
                if self.stopped.is_set():
                    break
                process = subprocess.Popen(['bash', str(self.root / 'receive.sh')],
                    stdout=subprocess.PIPE, stderr=None, env=env,
                    text=True, encoding='utf-8', start_new_session=True)
                self.process = process
            try:
                for line in process.stdout:
                    try:
                        event = json.loads(line)
                        kind = event.get('event')
                        if kind == 'message':
                            accepted = self.handler(event['topic'], event['payload'].encode())
                            with self.lock:
                                self.state['accepted'] += int(bool(accepted))
                        elif kind == 'connection':
                            with self.lock:
                                self.state.update(connected=bool(event['connected']), subscribed=False)
                        elif kind == 'subscription':
                            with self.lock:
                                self.state['subscribed'] = bool(event['subscribed'])
                        elif kind == 'rejected':
                            with self.lock:
                                self.state['rejected'] += 1
                    except Exception as exc:
                        with self.lock:
                            self.state['rejected'] += 1
                            count = self.state['rejected']
                        if count <= 3 or count % 100 == 0:
                            logger.warning('Rejected MQTT telemetry (%s: %s); count=%s',
                                           type(exc).__name__, str(exc)[:200], count)
            finally:
                process.stdout.close()
                process.wait()
                with self.lock:
                    self.process = None
                    self.state.update(connected=False, subscribed=False)
            if not self.stopped.is_set():
                logger.warning('C++ MQTT receiver exited; restarting in two seconds')
                self.stopped.wait(2)

    def status(self):
        with self.lock:
            return dict(self.state)

    def stop(self):
        self.stopped.set()
        with self.lock:
            process = self.process
            if process and process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
        if process:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        if self.thread:
            self.thread.join(timeout=5)
