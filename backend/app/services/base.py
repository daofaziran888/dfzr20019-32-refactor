"""模块服务基类：共享查询、登记、动作和统计骨架，业务差异留在各模块文件。

关键词 / 状态 / 字段筛选统一走 ``app.services.bridge_scope`` 的共用桥段资料筛选
规则；需要桥段授权范围治理的模块声明 ``SCOPE_GOVERNED = True`` 并提供
``scope_segment`` 归属解析，列表与按编号读取便会自动套用同一份有效授权范围。
"""
from __future__ import annotations

from typing import Any

from app.store import store
from app.services import bridge_scope


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None

    #: 是否受共用桥段资料授权范围治理（读数、传感器、桥段本身）。
    SCOPE_GOVERNED: bool = False
    #: 行内直接表达桥段归属的字段（子类可覆盖/扩展）。
    SCOPE_SEGMENT_FIELDS: list[str] = []

    def scope_segment(self, row: dict[str, Any]) -> str | None:
        for key in self.SCOPE_SEGMENT_FIELDS:
            value = row.get(key)
            if value not in (None, ""):
                return str(value)
        return None

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
        scope: bridge_scope.EffectiveScope | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        rows = bridge_scope.apply_query_filters(
            rows, self.LIST_FIELDS,
            filters=filters, keyword=keyword, status=status,
        )
        if scope is not None and self.SCOPE_GOVERNED:
            rows = [
                row for row in rows
                if bridge_scope.scope_allows_row(row, self, scope)
            ]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(
        self,
        entry_id: int,
        scope: bridge_scope.EffectiveScope | None = None,
    ) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        # 直取编号同样套用授权范围：范围外按「不存在或已归档」处理，不暴露资料。
        if not bridge_scope.entry_visible(self, entry, scope):
            return None
        return entry

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        scope: bridge_scope.EffectiveScope | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, scope=scope, actor=actor)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        scope: bridge_scope.EffectiveScope | None = None,
        actor: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        hold = self.ACTION_HOLD
        if hold and action == hold['action']:
            field = hold['match_field']
            if not entry.get(field):
                return None, f"缺少{field}，无法核验"
            if any(row.get(field) == entry[field] and row['status'] == hold['source_status']
                   for row in store.rows(hold['source'])):
                return None, hold['message']
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
