import time
from datetime import datetime, timezone

from fastapi import APIRouter

from .robots.models import RobotCreate
from .robots.store import RobotStore
from .snapshots import Fault, Snapshot


_DEVICES = (
    ('DEMO-G1-001', '迎宾小宇', 'unitree', 'G1', '192.168.1.101', '迎宾区'),
    ('DEMO-G1-002', '巡检小宇', 'unitree', 'G1', '192.168.1.102', '主展厅'),
    ('DEMO-G1-003', '备用小宇', 'unitree', 'G1', '192.168.1.103', '充电区'),
)


class DemoService:
    def __init__(self, robots: RobotStore):
        self.robots = robots

    def seed(self):
        old = time.time() - 60
        offline = {
            'observed_at': datetime.fromtimestamp(old, timezone.utc).isoformat(),
            'battery_percent': 62,
            'health_status': 'unknown',
            'operating_state': 'unknown',
            'temperature': None,
            'faults': [],
            'diagnostic_scope': '模拟离线设备，仅用于界面测试',
        }
        devices = [
            (
                RobotCreate(number=number, name=name, brand=brand, model=model, ip=ip, zone=zone, source='demo'),
                (offline, old) if number.endswith('003') else None,
            )
            for number, name, brand, model, ip, zone in _DEVICES
        ]
        added = self.robots.seed_demo(devices)
        self.update()
        return added

    def update(self):
        for row in self.robots.demo_devices():
            number = row['number']
            if number.endswith('003'):
                continue
            warning = number.endswith('002')
            faults = [Fault(code='DEMO_BATTERY_LOW', message='演示告警：电量偏低，请安排充电')] if warning else []
            snapshot = Snapshot(
                observed_at=datetime.now(timezone.utc),
                battery_percent=24 if warning else 86,
                health_status='warning' if warning else 'normal',
                operating_state='待机' if warning else '巡检中',
                temperature=39 if warning else 36,
                faults=faults,
                diagnostic_scope='模拟数据，仅用于界面测试',
            )
            self.robots.save_snapshot(row['id'], snapshot)

    def clear(self):
        self.robots.clear_demo()


def demo_router(demo: DemoService):
    router = APIRouter(prefix='/api/v1')

    @router.post('/demo')
    def seed_demo():
        return {'added': demo.seed()}

    @router.delete('/demo', status_code=204)
    def clear_demo():
        demo.clear()

    return router
