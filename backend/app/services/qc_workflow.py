"""质检办理流程应用服务：把共用桥段筛选规则、授权台账与质量标记模块串成一条
可回执、可回放、可移交续办的流程。路由层只做参数与 HTTP 映射，业务规则集中在此。
"""
from __future__ import annotations

import time
from typing import Any
from uuid import uuid4

from app.store import store
from app.services import qc_access
from app.services.bridge_scope import (
    EffectiveScope,
    ScopeDenied,
    effective_scope_for_actor,
    ensure_reading_allowed,
    raw_reading_segment,
)
from app.services.quality_flag import QualityFlagService

flag_service = QualityFlagService()


class QcWorkflowError(Exception):
    def __init__(self, message: str, status_code: int = 400, **extra: Any):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.extra = extra


def _new_application_no(actor: str) -> str:
    return f"QC-APP-{actor}-{int(time.time() * 1000) % 10_000_000}-{uuid4().hex[:6]}"


def _reject_application(
    *,
    application_no: str,
    actor: str,
    scope: EffectiveScope | None,
    ref: Any,
    basis: str,
    flag_type: str,
    reason: str,
    reading: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """登记一条「未受理」申请并在拒用依据台账留痕。"""
    app = qc_access.save_application(
        {
            "application_no": application_no,
            "flag_id": None,
            "reading_ref": str(ref) if ref is not None else None,
            "reading_id": (reading or {}).get("id"),
            "segment": raw_reading_segment(reading) if reading else None,
            "flag_type": flag_type,
            "reason": reason,
            "actor": actor,
            "scope_code": scope.scope_code if scope else None,
            "state": qc_access.STATE_REJECTED,
            "receipt_token": None,
            "handler": None,
            "handover_to": None,
            "reject_reason": basis,
            "history": [
                {"at": time.time(), "event": "提交标记申请", "actor": actor},
                {"at": time.time(), "event": "未受理并记录拒用依据", "actor": "bridge_scope",
                 "note": basis},
            ],
            "created_at": time.time(),
            "decided_at": time.time(),
            "updated_at": time.time(),
        }
    )
    qc_access.record_rejection(
        basis=basis,
        actor=actor,
        scope_code=scope.scope_code if scope else None,
        target_ref=str(ref) if ref is not None else None,
        application_no=application_no,
    )
    return app


def submit_mark_application(
    *,
    actor: str | None,
    reading_ref: str | int | None = None,
    reading_id: int | None = None,
    flag_type: str = "质量核查",
    reason: str = "",
    application_no: str | None = None,
    scope: EffectiveScope | None = None,
) -> dict[str, Any]:
    """提交质量标记申请；相同申请编号回放原决定，绝不再次注册标记。"""
    actor = (actor or "").strip()

    # 1) 回执/重复提交回放：撤权以后相同申请编号仍返回原申请与原回执。
    if application_no:
        existing = qc_access.get_application(application_no.strip())
        if existing is not None:
            return {
                "replayed": True,
                "application": existing,
                "flag": store.find("quality_flag", existing["flag_id"])
                if existing.get("flag_id") else None,
                "message": "相同质检回执查询：返回原申请决定，未再次注册标记",
            }

    if not actor:
        raise QcWorkflowError(
            "缺少办理人身份：请通过 X-Operator 请求头或 actor 字段提供操作员编号（如 ES4）",
            400,
        )

    app_no = (application_no or _new_application_no(actor)).strip()
    ref = reading_ref if reading_ref is not None else reading_id
    if ref is None or str(ref).strip() == "":
        raise QcWorkflowError("缺少目标读数：请提供 reading_ref（读数 id / 登记编号 / 传感器编号）", 422)

    if scope is None:
        scope = effective_scope_for_actor(actor)

    # 2) 当前有效委派核验（动作时实时查询，不采信撤权前旧客户端携带的身份）。
    if scope is None or not scope.active or not scope.segments:
        basis = (
            f"办理人 {actor} 当前无有效质检委派（主管可能已收回 ES4 的质检委派），"
            "不能添加新的质量标记；原已提交申请可按原申请编号查询办理去处"
        )
        app = _reject_application(
            application_no=app_no, actor=actor, scope=scope, ref=ref,
            basis=basis, flag_type=flag_type, reason=reason,
        )
        raise QcWorkflowError(basis, 403, application=app, basis=basis)

    # 3) 目标读数走共用桥段资料筛选规则核查。
    try:
        reading = ensure_reading_allowed(ref, scope)
    except ScopeDenied as denied:
        app = _reject_application(
            application_no=app_no, actor=actor, scope=scope, ref=ref,
            basis=denied.basis, flag_type=flag_type, reason=reason,
        )
        raise QcWorkflowError(
            denied.message, denied.status_code, application=app, basis=denied.basis
        )

    # 4) 登记质量标记，并执行原有「添加标记」动作（动作内部再次走同一范围规则）。
    reading_code = reading.get("登记编号") or str(reading["id"])
    values = {
        "原始读数编号": reading_code,
        "标记类型": flag_type or "质量核查",
        "标记理由": reason or f"对读数 {reading_code} 执行质量核查",
        "标记人": actor,
        "负责人": actor,
        "登记编号": f"QF-RQ32-{uuid4().hex[:8]}",
        "生效版本": scope.scope_code or "RQ32",
        "备注说明": f"质检申请 {app_no} 办理；授权范围 {scope.scope_code}（{'、'.join(scope.segments)}）",
    }
    flag, missing = flag_service.create_entry(values)
    if missing:
        raise QcWorkflowError(f"质量标记缺少必填字段：{'、'.join(missing)}", 422)

    updated_flag, message = flag_service.run_action(
        flag["id"], "添加标记", scope=scope, actor=actor
    )
    if updated_flag is None:
        # 动作层拒绝（理论上前面已核验，这里是兜底）：把已登记草稿留痕为未受理。
        basis = message
        app = _reject_application(
            application_no=app_no, actor=actor, scope=scope, ref=ref,
            basis=basis, flag_type=flag_type, reason=reason, reading=reading,
        )
        raise QcWorkflowError(basis, 403, application=app, basis=basis)

    receipt_token = uuid4().hex
    now = time.time()
    app = qc_access.save_application(
        {
            "application_no": app_no,
            "flag_id": updated_flag["id"],
            "reading_ref": reading_code,
            "reading_id": reading.get("id"),
            "segment": raw_reading_segment(reading),
            "flag_type": flag_type,
            "reason": reason,
            "actor": actor,
            "scope_code": scope.scope_code,
            "state": qc_access.STATE_CONFIRMED,
            "receipt_token": receipt_token,
            "handler": actor,
            "handover_to": None,
            "reject_reason": None,
            "history": [
                {"at": now - 0.01, "event": "提交标记申请", "actor": actor},
                {"at": now, "event": "添加标记已确认（有效权限内）", "actor": actor,
                 "note": f"质量标记 id={updated_flag['id']}，读数 {reading_code}"},
            ],
            "created_at": now - 0.01,
            "decided_at": now,
            "updated_at": now,
        }
    )
    return {
        "replayed": False,
        "ok": True,
        "application": app,
        "receipt_token": receipt_token,
        "flag": updated_flag,
        "message": message or "质量标记已添加并确认",
    }


def query_application(application_no: str) -> dict[str, Any]:
    app = qc_access.get_application(application_no)
    if app is None:
        raise QcWorkflowError(f"质检申请 {application_no} 不存在", 404)
    return app


def query_receipt(application_no: str, receipt_token: str | None = None) -> dict[str, Any]:
    app = query_application(application_no)
    if receipt_token and app.get("receipt_token") and app["receipt_token"] != receipt_token:
        raise QcWorkflowError("质检回执令牌不匹配", 409, application=app)
    return {
        "application_no": app["application_no"],
        "state": app["state"],
        "receipt_token": app.get("receipt_token"),
        "handler": app.get("handler"),
        "actor": app.get("actor"),
        "reading_ref": app.get("reading_ref"),
        "flag_id": app.get("flag_id"),
        "handover_to": app.get("handover_to"),
        "reject_reason": app.get("reject_reason"),
        "confirmed": app["state"] == qc_access.STATE_CONFIRMED,
        "message": "回执查询成功：返回原申请记录，未重复注册标记",
    }


def list_applications(actor: str | None = None, state: str | None = None) -> list[dict[str, Any]]:
    return qc_access.list_applications(actor=actor, state=state)


def takeover_application(application_no: str, successor: str | None) -> dict[str, Any]:
    """符合授权的继任人员接手「待移交」申请；已有合法质量标记记录作为续办依据。"""
    app = query_application(application_no)
    if app["state"] == qc_access.STATE_CONFIRMED:
        return {
            "replayed": True,
            "ok": True,
            "application": app,
            "flag": store.find("quality_flag", app["flag_id"]) if app.get("flag_id") else None,
            "message": "该申请已确认，原合法记录继续有效，无需重复续办",
        }
    if app["state"] == qc_access.STATE_REJECTED:
        raise QcWorkflowError("未受理申请不能移交续办", 409, application=app)

    successor = (successor or "").strip()
    if not successor:
        raise QcWorkflowError("缺少继任办理人身份（successor 或 X-Operator）", 400)

    scope = effective_scope_for_actor(successor, scope_code=app.get("scope_code"))
    if scope is None or not scope.active or not scope.segments:
        raise QcWorkflowError(
            f"继任人 {successor} 不持有范围 {app.get('scope_code')} 的有效质检委派，不能接手",
            403,
            application=app,
        )
    if scope.scope_code != app.get("scope_code"):
        raise QcWorkflowError(
            f"继任人 {successor} 的授权范围 {scope.scope_code} 与原申请范围 "
            f"{app.get('scope_code')} 不一致，不能接手",
            403,
            application=app,
        )

    flag_id = app.get("flag_id")
    flag = store.find("quality_flag", flag_id) if flag_id else None
    if flag is None:
        raise QcWorkflowError(
            "原申请关联的合法质量标记记录缺失，无法以原记录为依据续办", 409, application=app
        )

    # 续办确认前，用继任人当前授权对原读数再走同一规则核验。
    try:
        ensure_reading_allowed(app.get("reading_ref"), scope)
    except ScopeDenied as denied:
        raise QcWorkflowError(denied.message, denied.status_code, basis=denied.basis, application=app)

    updated_flag, message = flag_service.run_action(
        flag["id"], "添加标记", scope=scope, actor=successor
    )
    if updated_flag is None:
        raise QcWorkflowError(message, 409, application=app)

    now = time.time()
    app["state"] = qc_access.STATE_CONFIRMED
    app["handler"] = successor
    app["handover_to"] = None
    app["decided_at"] = now
    app["updated_at"] = now
    app.setdefault("history", []).append(
        {
            "at": now,
            "event": "授权继任人接手并完成确认",
            "actor": successor,
            "note": (
                f"以原申请 {application_no} 与既有质量标记 id={flag['id']}（原经办人 "
                f"{app.get('actor')}，读数 {app.get('reading_ref')}）为续办依据；{message}"
            ),
        }
    )
    saved = qc_access.save_application(app)
    return {
        "replayed": False,
        "ok": True,
        "application": saved,
        "flag": updated_flag,
        "message": f"继任人 {successor} 已接手原申请 {application_no} 并完成质量标记确认",
    }


def process_handover_credential(code: str, processor: str | None) -> dict[str, Any]:
    """核查员处理 ES4 已打印的夜班 CSV 交接凭据；签发委派失效即权限冲突（409）。"""
    credential = qc_access.get_credential(code)
    if credential is None:
        raise QcWorkflowError(f"交接凭据 {code} 不存在", 404)
    if credential["status"] == "processed":
        return {
            "replayed": True,
            "ok": True,
            "credential": credential,
            "message": "交接凭据已处理，重复办理按原结果返回",
        }

    issuer = credential["actor"]
    delegation = qc_access.active_delegation(issuer)
    if delegation is None or delegation.get("scope_code") != credential["scope_code"]:
        reason = (
            f"权限冲突：交接凭据 {code} 由操作员 {issuer} 凭质检范围 "
            f"{credential['scope_code']} 的委派打印，该委派已被主管收回（或范围不一致）；"
            f"核查员 {processor or '未具名'} 不能依据撤权前打印的旧凭据办理夜班 CSV 资料交接"
        )
        qc_access.mark_credential_conflict(code, reason)
        qc_access.record_rejection(
            basis=reason,
            actor=processor or issuer,
            scope_code=credential["scope_code"],
            target_ref=code,
        )
        conflicted = qc_access.get_credential(code)
        raise QcWorkflowError(reason, 409, credential=conflicted, basis=reason)

    updated = qc_access.mark_credential_processed(code, processor)
    return {
        "replayed": False,
        "ok": True,
        "credential": updated,
        "message": f"交接凭据 {code} 已由核查员 {processor or '未具名'} 核验并办理",
    }
