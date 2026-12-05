"""桥梁分段领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class BridgeSegService(BaseModuleService):
    MODULE = "bridge_seg"
    ENTITY = "桥段"
    OPERATION_TERM = "登记桥段"
    ACTION_HOLD = None
    SCOPE_GOVERNED = True
    SCOPE_SEGMENT_FIELDS = ["段号"]
    LIST_FIELDS = ["段号", "起点桩号", "终点桩号", "结构类型", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["段号", "起点桩号", "终点桩号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记桥段": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
