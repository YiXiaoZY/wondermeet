from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..brands import BRAND_MAP
from ..common import validate_lan_ip


class RobotCreate(BaseModel):
    number: str = Field(min_length=1, max_length=32, pattern=r'^[A-Za-z0-9_-]+$')
    name: str = Field(min_length=1, max_length=60)
    brand: str
    model: str = Field(min_length=1, max_length=40)
    ip: str
    port: int = Field(default=8091, ge=1, le=65535)
    zone: str = Field(default='主展厅', min_length=1, max_length=40)
    source: Literal['real', 'demo'] = 'real'

    @field_validator('name', 'model', 'zone', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator('brand')
    @classmethod
    def valid_brand(cls, value):
        if value not in BRAND_MAP:
            raise ValueError('未知品牌')
        return value

    _ip = field_validator('ip')(validate_lan_ip)


class RobotUpdate(BaseModel):
    """允许修改的登记信息：备注名称、设备型号；编号、IP、端口等保持固定。"""
    name: str | None = Field(default=None, min_length=1, max_length=60)
    model: str | None = Field(default=None, min_length=1, max_length=40)

    @field_validator('name', 'model', mode='before')
    @classmethod
    def trim(cls, value):
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode='after')
    def require_change(self):
        if self.name is None and self.model is None:
            raise ValueError('请至少提供设备名称或设备型号')
        return self
