"""Scheduled action sequences: API payloads and normalized schedule shapes."""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, field_validator


class WaitStep(BaseModel):
    """The operator explicitly asks the sequence to pause between actions."""

    type: Literal['wait']
    seconds: float = Field(ge=0.1, le=3600)


class StateStep(BaseModel):
    type: Literal['state']
    state: str = Field(min_length=1, max_length=32)
    # 动作发出后桥端通常还要执行几百毫秒到几秒；留一个可选的缓冲时间。
    wait_after: float = Field(default=0, ge=0, le=3600)


class ActionStep(BaseModel):
    type: Literal['action']
    action_id: str = Field(pattern=r'^[a-z][a-z0-9_-]{0,31}$')
    wait_after: float = Field(default=0, ge=0, le=3600)


ScheduleStep = Annotated[
    Union[WaitStep, StateStep, ActionStep],
    Field(discriminator='type'),
]


class ScheduleCreate(BaseModel):
    """Create or replace one scheduled task.

    ``repeat_count`` counts the first run: 1 means run once, 0 means loop until
    stopped. ``robot_ids`` always holds the targets; single mode requires exactly
    one and group mode accepts up to 32 same-model robots. ``enabled`` is the
    on/off switch: turning it on starts the sequence immediately.
    """

    name: str = Field(min_length=1, max_length=60)
    mode: Literal['single', 'group']
    brand: str = Field(min_length=1, max_length=40)
    model: str = Field(min_length=1, max_length=40)
    robot_ids: list[str] = Field(min_length=1, max_length=32)
    steps: list[ScheduleStep] = Field(min_length=1, max_length=50)
    repeat_count: int = Field(default=1, ge=0, le=1000)
    loop_delay_seconds: float = Field(default=0, ge=0, le=3600)
    operator: str | None = Field(default=None, max_length=32)
    enabled: bool = False

    @field_validator('name', 'brand', 'model')
    @classmethod
    def trim_text(cls, value: str):
        value = value.strip()
        if not value:
            raise ValueError('不能为空')
        return value

    @field_validator('operator', mode='before')
    @classmethod
    def trim_operator(cls, value):
        if isinstance(value, str):
            value = value.strip()
        return value or None

    @field_validator('robot_ids')
    @classmethod
    def unique_robot_ids(cls, value: list[str]):
        cleaned = [item.strip() for item in value if item.strip()]
        if not cleaned:
            raise ValueError('至少选择一台机器人')
        if len(set(cleaned)) != len(cleaned):
            raise ValueError('机器人不能重复选择')
        return cleaned


class ScheduleStopRequest(BaseModel):
    operator: str | None = Field(default=None, max_length=32)


__all__ = [
    'ActionStep', 'ScheduleCreate', 'ScheduleStep', 'ScheduleStopRequest', 'StateStep',
    'WaitStep',
]
