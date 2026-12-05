"""质检范围 / 委派 / 夜班交接凭据 / 质量标记回执的场景接口。

本路由是对通用资源接口的场景化编排；所有资料可见性与标记核验都调用
``app.services.bridge_scope`` 的共用桥段资料筛选规则，与
``GET /api/raw_reading``、``GET /api/raw_reading/export`` 同一份有效授权范围。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.services import qc_access, qc_workflow
from app.services.bridge_scope import SCOPE_RULE_EXPLANATION, resolve_actor
from app.services.raw_reading import RawReadingService

router = APIRouter(prefix="/api/qc", tags=["质检授权与夜班交接"])


class ScopeBody(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    title: str | None = None
    segments: list[str] = Field(default_factory=list)
    approved_by: str | None = None
    note: str | None = None


class DelegationBody(BaseModel):
    actor: str = Field(min_length=1, max_length=64)
    scope_code: str = Field(min_length=1, max_length=64)
    granted_by: str | None = None
    note: str | None = None


class RevokeBody(BaseModel):
    delegation_id: int | None = None
    actor: str | None = None
    revoked_by: str | None = None
    reason: str | None = None


class CredentialBody(BaseModel):
    code: str | None = None
    actor: str = Field(min_length=1, max_length=64)
    scope_code: str = Field(min_length=1, max_length=64)
    batch_ref: str | None = None
    filters: dict | None = None
    token: str | None = None


class ProcessCredentialBody(BaseModel):
    processor: str | None = None


class MarkApplicationBody(BaseModel):
    application_no: str | None = None
    reading_ref: str | int | None = None
    reading_id: int | None = None
    flag_type: str = "质量核查"
    reason: str = ""
    actor: str | None = None


class TakeoverBody(BaseModel):
    successor: str = Field(min_length=1, max_length=64)


class ReceiptQueryBody(BaseModel):
    application_no: str = Field(min_length=1, max_length=128)
    receipt_token: str | None = None


def _raise_workflow(error: qc_workflow.QcWorkflowError) -> None:
    detail: dict = {"message": error.message, "basis": error.extra.get("basis")}
    detail.update({k: v for k, v in error.extra.items() if k != "basis"})
    raise HTTPException(status_code=error.status_code, detail=detail)


@router.get("/scope-rule")
def scope_rule() -> dict:
    """共用桥段资料筛选规则的统一写法（列表/CSV/添加标记共同引用）。"""
    return {
        "rule_code": "BRIDGE-MATERIAL-SCOPE-RULE",
        "explanation": SCOPE_RULE_EXPLANATION,
        "keyword_field": RawReadingService.LIST_FIELDS[0],
        "status_field": "status",
        "filter_fields": RawReadingService.LIST_FIELDS,
        "paging": {"page_param": "page", "size_param": "size", "size_default": 20, "size_max": 200},
        "csv_columns": ["id", *RawReadingService.LIST_FIELDS, "status"],
        "used_by": [
            "GET /api/raw_reading（读数分页查询）",
            "GET /api/raw_reading/export（夜班 CSV 资料交接）",
            "POST /api/quality_flag/{entry_id}/actions（添加标记核验）",
            "GET /api/raw_reading/{entry_id}（按编号直取）",
            "POST /api/qc/mark-applications（质检标记申请/回执）",
        ],
    }


# ---------------------------------------------------------------- 质检范围

@router.get("/scopes")
def list_scopes() -> list[dict]:
    return qc_access.list_scopes()


@router.post("/scopes")
def put_scope(body: ScopeBody) -> dict:
    return qc_access.put_scope(
        body.code.strip(), body.title, [s.strip() for s in body.segments if s.strip()],
        body.approved_by, body.note,
    )


@router.get("/scopes/{code}")
def get_scope(code: str) -> dict:
    scope = qc_access.get_scope(code)
    if scope is None:
        raise HTTPException(404, detail=f"质检范围 {code} 不存在")
    return scope


# ---------------------------------------------------------------- 委派

@router.get("/delegations")
def list_delegations(actor: str | None = None) -> list[dict]:
    return qc_access.list_delegations(actor=actor)


@router.post("/delegations")
def grant_delegation(body: DelegationBody) -> dict:
    if qc_access.get_scope(body.scope_code.strip()) is None:
        raise HTTPException(
            404,
            detail=f"质检范围 {body.scope_code} 不存在，请先 POST /api/qc/scopes 登记批准范围",
        )
    return qc_access.grant_delegation(
        body.actor.strip(), body.scope_code.strip(), body.granted_by, body.note
    )


@router.post("/delegations/revoke")
def revoke_delegation(body: RevokeBody) -> dict:
    delegation = qc_access.revoke_delegation(
        delegation_id=body.delegation_id,
        actor=(body.actor or "").strip() or None,
        revoked_by=body.revoked_by,
        reason=body.reason,
    )
    if delegation is None:
        raise HTTPException(404, detail="未找到可收回的质检委派（请提供 delegation_id 或 actor）")
    return {"ok": True, "delegation": delegation,
            "message": f"已收回 {delegation['actor']} 的 {delegation['scope_code']} 质检委派"}


@router.post("/delegations/{delegation_id}/revoke")
def revoke_delegation_by_id(delegation_id: int, body: RevokeBody) -> dict:
    body.delegation_id = delegation_id
    return revoke_delegation(body)


# ---------------------------------------------------------------- 交接凭据

@router.get("/handover-credentials")
def list_credentials(actor: str | None = None) -> list[dict]:
    return qc_access.list_credentials(actor=actor)


@router.post("/handover-credentials")
def create_credential(body: CredentialBody) -> dict:
    from uuid import uuid4

    code = (body.code or f"HC-{body.actor.strip()}-{uuid4().hex[:8]}").strip()
    return qc_access.create_credential(
        code=code,
        actor=body.actor.strip(),
        scope_code=body.scope_code.strip(),
        token=body.token or f"hc-token-{uuid4().hex}",
        batch_ref=body.batch_ref,
        filters_snapshot=body.filters or {},
    )


@router.get("/handover-credentials/{code}")
def get_credential(code: str) -> dict:
    credential = qc_access.get_credential(code)
    if credential is None:
        raise HTTPException(404, detail=f"交接凭据 {code} 不存在")
    return credential


@router.post("/handover-credentials/{code}/process")
def process_credential(code: str, body: ProcessCredentialBody, request: Request) -> dict:
    processor = (body.processor or resolve_actor(request) or "").strip() or None
    try:
        return qc_workflow.process_handover_credential(code, processor)
    except qc_workflow.QcWorkflowError as error:
        _raise_workflow(error)


# ---------------------------------------------------------------- 标记申请/回执

@router.post("/mark-applications")
def submit_mark_application(body: MarkApplicationBody, request: Request) -> dict:
    actor = (body.actor or resolve_actor(request) or "").strip() or None
    try:
        return qc_workflow.submit_mark_application(
            actor=actor,
            reading_ref=body.reading_ref,
            reading_id=body.reading_id,
            flag_type=body.flag_type,
            reason=body.reason,
            application_no=body.application_no,
        )
    except qc_workflow.QcWorkflowError as error:
        _raise_workflow(error)


@router.get("/mark-applications")
def list_mark_applications(actor: str | None = None, state: str | None = None) -> list[dict]:
    return qc_workflow.list_applications(actor=actor, state=state)


@router.get("/mark-applications/{application_no}")
def get_mark_application(application_no: str) -> dict:
    try:
        return qc_workflow.query_application(application_no)
    except qc_workflow.QcWorkflowError as error:
        _raise_workflow(error)


@router.post("/mark-applications/{application_no}/takeover")
def takeover_mark_application(application_no: str, body: TakeoverBody, request: Request) -> dict:
    successor = (body.successor or resolve_actor(request) or "").strip()
    try:
        return qc_workflow.takeover_application(application_no, successor)
    except qc_workflow.QcWorkflowError as error:
        _raise_workflow(error)


@router.post("/receipts/query")
def query_receipt(body: ReceiptQueryBody) -> dict:
    try:
        return qc_workflow.query_receipt(body.application_no, body.receipt_token)
    except qc_workflow.QcWorkflowError as error:
        _raise_workflow(error)


@router.get("/rejections")
def list_rejections(actor: str | None = None) -> list[dict]:
    return qc_access.list_rejections(actor=actor)
