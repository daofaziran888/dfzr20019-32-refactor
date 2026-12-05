"""数据标记领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

「添加标记」动作在状态流转前，先用共用的桥段资料筛选规则
（``app.services.bridge_scope``）核查标记指向的原始读数是否落在调用方
当前有效授权范围内；未获准则不改状态，并把拒用依据写入质检台账。
"""
from __future__ import annotations

import time
from typing import Any

from app.store import store
from app.services import bridge_scope, qc_access
from app.services.base import BaseModuleService


class QualityFlagService(BaseModuleService):
    MODULE = "quality_flag"
    ENTITY = "质量标记"
    OPERATION_TERM = "添加标记"
    ACTION_HOLD = None
    LIST_FIELDS = ["原始读数编号", "标记类型", "标记理由", "标记人", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["原始读数编号", "标记类型", "标记理由"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"添加标记": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _record_action_denial(
        self,
        entry: dict[str, Any],
        scope: bridge_scope.EffectiveScope,
        basis: str,
    ) -> None:
        """把动作层拒用依据落到 qc_rejections 与一条「未受理」申请，供回执查询。"""
        ref = str(entry.get("原始读数编号") or "")
        application_no = f"QC-ACTION-FLAG-{entry.get('id')}"
        qc_access.record_rejection(
            basis=basis,
            actor=scope.actor,
            scope_code=scope.scope_code,
            target_ref=ref,
            application_no=application_no,
        )
        app = qc_access.get_application(application_no)
        history = (app or {}).get("history", [])
        now = time.time()
        history.append(
            {
                "at": now,
                "event": "添加标记动作被拒绝并记录拒用依据",
                "actor": scope.actor,
                "note": basis,
            }
        )
        qc_access.save_application(
            {
                "application_no": application_no,
                "flag_id": entry.get("id"),
                "reading_ref": ref,
                "reading_id": None,
                "segment": None,
                "flag_type": entry.get("标记类型"),
                "reason": entry.get("标记理由"),
                "actor": scope.actor or entry.get("标记人") or "未知",
                "scope_code": scope.scope_code,
                "state": qc_access.STATE_REJECTED,
                "receipt_token": None,
                "handler": None,
                "handover_to": None,
                "reject_reason": basis,
                "history": history,
                "created_at": (app or {}).get("created_at") or now,
                "decided_at": now,
                "updated_at": now,
            }
        )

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

        # 添加标记动作使用原有桥段资料查询范围（与读数列表、CSV 同一份规则）。
        if action == "添加标记" and scope is not None:
            try:
                bridge_scope.ensure_reading_allowed(entry.get("原始读数编号"), scope)
            except bridge_scope.ScopeDenied as denied:
                self._record_action_denial(entry, scope, denied.basis)
                return None, f"添加标记被拒绝（已记录拒用依据）：{denied.basis}"

        return super()._run_action(entry_id, action, scope=scope, actor=actor)
