"""共用桥段资料筛选规则的兼容入口。

实现集中在 ``app.services.bridge_scope``；本模块仅按常见命名再导出，
方便按 ``app.services.scope_rule`` 引用同一套规则（单一实现，无重复逻辑）。
"""
from __future__ import annotations

from app.services.bridge_scope import (
    SCOPE_RULE_CODE,
    SCOPE_RULE_EXPLANATION,
    EffectiveScope,
    ScopeDenied,
    apply_query_filters,
    effective_scope_for_actor,
    ensure_reading_allowed,
    entry_visible,
    resolve_actor,
    resolve_scope,
    resolve_reading,
    row_segment,
    scope_allows_row,
    raw_reading_segment,
)

__all__ = [
    "SCOPE_RULE_CODE",
    "SCOPE_RULE_EXPLANATION",
    "EffectiveScope",
    "ScopeDenied",
    "apply_query_filters",
    "effective_scope_for_actor",
    "ensure_reading_allowed",
    "entry_visible",
    "resolve_actor",
    "resolve_scope",
    "resolve_reading",
    "row_segment",
    "scope_allows_row",
    "raw_reading_segment",
]
