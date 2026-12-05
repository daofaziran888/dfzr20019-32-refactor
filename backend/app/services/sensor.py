"""传感器注册领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class SensorService(BaseModuleService):
    MODULE = "sensor"
    ENTITY = "传感器"
    OPERATION_TERM = "注册传感器"
    ACTION_HOLD = None
    SCOPE_GOVERNED = True
    SCOPE_SEGMENT_FIELDS = ["安装桥段"]
    LIST_FIELDS = ["传感器编号", "安装桥段", "测量类型", "采样频率", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["传感器编号", "安装桥段", "测量类型"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"注册传感器": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
