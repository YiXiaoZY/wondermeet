import time
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class Fault(BaseModel):
    code: str = Field(max_length=80)
    message: str = Field(max_length=300)
    severity: Literal['warning', 'fault'] = 'warning'
    source: str | None = Field(default=None, max_length=120)
    raw_value: int | None = Field(default=None, ge=0, le=4294967295)


class ArmReading(BaseModel):
    """单条臂的姿态读数；关节角与夹爪都是弧度（xarm_teleop 的 Float64MultiArray 原值）。"""

    joints: list[float] = Field(default_factory=list, max_length=16)
    gripper: float | None = None
    fresh: bool | None = None


class ArmPair(BaseModel):
    leader: ArmReading | None = None
    follower: ArmReading | None = None


class ArmsSnapshot(BaseModel):
    """未来动力 Vlai X1：左右臂 × 主臂/从臂 四组读数。"""

    left: ArmPair | None = None
    right: ArmPair | None = None


class Snapshot(BaseModel):
    observed_at: datetime
    battery_percent: float | None = Field(default=None, ge=0, le=100)
    health_status: Literal['normal', 'warning', 'fault', 'unknown'] = 'unknown'
    operating_state: str = Field(default='unknown', max_length=80)
    temperature: float | None = Field(default=None, ge=-50, le=200)
    faults: list[Fault] = Field(default_factory=list, max_length=100)
    diagnostic_scope: str = Field(default='尚未确认诊断覆盖范围', max_length=300)
    mode_machine: int | None = Field(default=None, ge=0, le=255)
    fsm_id: int | None = Field(default=None, ge=0, le=4294967295)
    fsm_mode: int | None = Field(default=None, ge=0, le=4294967295)
    task_id: int | None = Field(default=None, ge=0, le=4294967295)
    task_time: float | None = Field(default=None, allow_inf_nan=False)
    motion_observed_at: datetime | None = None
    motion_state_status: Literal['fresh', 'timeout', 'unavailable'] = 'unavailable'
    # 智元 X2 的桥直接用温度本身作来源标记（battery_temperature），其余品牌用
    # motor_max / battery_or_bms_max；三种写法都接受，前端只区分是否电机温度。
    temperature_source: Literal['motor_max', 'battery_or_bms_max', 'battery_temperature'] | None = None
    battery_current: float | None = None
    battery_voltage: float | None = None
    battery_temperature: float | None = None
    battery_bms_temperature: float | None = None
    bms_error_raw: int | None = Field(default=None, ge=-128, le=127)
    selftest_raw: str | None = Field(default=None, max_length=1000)
    battery_alarm_raw: str | None = Field(default=None, max_length=1000)
    mainboard_state_raw: list[int] = Field(default_factory=list, max_length=6)
    # 未来动力 Vlai X1 只有臂部读数，没有电池/温度；其它品牌不填这个字段。
    arms: ArmsSnapshot | None = None

    @field_validator('observed_at')
    @classmethod
    def valid_time(cls, value):
        if value.tzinfo is None:
            raise ValueError('采集时间必须包含时区')
        age = time.time() - value.timestamp()
        if age < -15 or age > 30:
            raise ValueError('采集时间超时，请检查机器人与电脑时钟')
        return value

    def effective_health(self):
        if any(f.severity == 'fault' for f in self.faults):
            return 'fault'
        if self.faults and self.health_status in ('normal', 'unknown'):
            return 'warning'
        return self.health_status
