"""质检授权与回执流程的兼容入口。

台账实现见 ``app.services.qc_access``，编排见 ``app.services.qc_workflow``；
本模块统一再导出常用对象，供测试或外部脚本按 ``app.services.qc`` 引用。
"""
from __future__ import annotations

from app.services import qc_access
from app.services.qc_access import (
    STATE_CONFIRMED,
    STATE_PENDING_HANDOVER,
    STATE_REJECTED,
    database,
    get_application,
    get_scope,
    list_applications,
    list_delegations,
    list_rejections,
    list_scopes,
    active_delegation,
    grant_delegation,
    put_scope,
    record_rejection,
    revoke_delegation,
    seed_scenario,
    create_credential,
    get_credential,
    list_credentials,
)
from app.services.qc_workflow import (
    QcWorkflowError,
    process_handover_credential,
    query_application,
    query_receipt,
    submit_mark_application,
    takeover_application,
)

__all__ = [
    "qc_access",
    "STATE_CONFIRMED",
    "STATE_PENDING_HANDOVER",
    "STATE_REJECTED",
    "database",
    "get_application",
    "get_scope",
    "list_applications",
    "list_delegations",
    "list_rejections",
    "list_scopes",
    "active_delegation",
    "grant_delegation",
    "put_scope",
    "record_rejection",
    "revoke_delegation",
    "seed_scenario",
    "create_credential",
    "get_credential",
    "list_credentials",
    "QcWorkflowError",
    "process_handover_credential",
    "query_application",
    "query_receipt",
    "submit_mark_application",
    "takeover_application",
]
