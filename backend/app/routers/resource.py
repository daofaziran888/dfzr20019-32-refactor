"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。

读数分页查询与夜班 CSV 资料交接共用 ``bridge_scope`` 的同一条桥段资料筛选规则
（关键词 / 状态 / 字段筛选口径 + 有效授权范围），接口入参与输出契约不变；
CSV 列与数值保持原样，仅按同一份授权范围收敛可见行。
"""
from __future__ import annotations

import csv
import io
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import bridge_scope, service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


def field_filters(service, request: Request) -> dict[str, str]:
    """从查询串提取 LIST_FIELDS 同名字段筛选；空白值剔除（原查询口径）。"""
    return {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }


def action_scope(request: Request, payload: ActionPayload) -> bridge_scope.EffectiveScope | None:
    """动作入口的有效范围：请求头/查询身份优先，请求体 operator/actor 兜底。"""
    scope = bridge_scope.resolve_scope(request)
    if scope is not None and scope.actor:
        return scope
    actor = (payload.operator or payload.actor or "").strip()
    if actor:
        return bridge_scope.effective_scope_for_actor(actor)
    return scope


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    """分页查询：关键词/状态/字段筛选与授权范围统一走共用桥段资料筛选规则。"""
    service = require_service(module)
    filters = field_filters(service, request)
    scope = bridge_scope.resolve_scope(request)
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size, scope=scope)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    """夜班 CSV 资料交接导出：与分页查询使用同一份筛选口径和有效授权范围。

    CSV 表头仍为 ``id + LIST_FIELDS + status``，可见行的列值与原导出完全一致；
    仅按共用授权范围收敛行集合（RQ32 仅东段时西段同名设备不导出）。
    """
    service = require_service(module)
    filters = field_filters(service, request)
    scope = bridge_scope.resolve_scope(request)
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000, scope=scope)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    headers = {"Content-Disposition": f'attachment; filename="{module}.csv"'}
    if scope is not None:
        headers["X-Authorization-Scope"] = scope.scope_code or "none"
        headers["X-Scope-Active"] = "true" if scope.active else "false"
        # HTTP 头只能走 latin-1：桥段名按 UTF-8 百分号编码，需要时解码即可。
        headers["X-Scope-Segments"] = quote("|".join(scope.segments))
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers=headers,
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int, request: Request) -> dict[str, Any]:
    """按编号直取：同样套用授权范围，范围外记录按不存在处理，不暴露资料。"""
    service = require_service(module)
    scope = bridge_scope.resolve_scope(request)
    entry = service.get_entry(entry_id, scope=scope)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload, request: Request) -> ActionResult:
    """模块动作：质量标记「添加标记」在服务层按共用桥段范围核查并记录拒用依据。"""
    service = require_service(module)
    scope = action_scope(request, payload)
    entry, message = service.run_action(entry_id, payload.action.strip(), scope=scope)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
