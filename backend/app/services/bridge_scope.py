"""共用的桥段资料筛选规则：读数分页查询、夜班 CSV 交接与质量标记核验的唯一口径。

收拢前，读数分页查询（``GET /api/raw_reading``）与夜班 CSV 资料交接
（``GET /api/raw_reading/export``）两处各自解释一遍「关键词 / 状态 / 字段筛选
+ 桥段范围」；质量标记的「添加标记」动作又需要同一套桥段资料范围。本模块把
这条规则抽成共用的桥段资料筛选规则，三个入口都调用同一条规则：

- 接口入参（keyword/status/page/size 与 LIST_FIELDS 同名筛选）与输出契约不变；
- CSV 仍只写 ``id + LIST_FIELDS + status``，列与数值不变；
- 空白字段仍按原查询口径解释：路由层剔除空白值，空白筛选等同不筛选；
- 存在有效授权范围 ``EffectiveScope`` 时，只放行所属桥段命中批准桥段的资料
  （如质检范围 RQ32 仅批准「东段」）；查询、CSV、添加标记共用同一份 scope；
- 委派被收回后，办理人不再持有有效 scope（fail-closed），授权范围外的资料
  不能经空筛选、字段筛选或按编号直取暴露；旧客户端请求在动作时按当前
  有效授权重新核验，不能凭撤权前的请求开新标记。

两处原有的范围解释统一引用 :data:`SCOPE_RULE_EXPLANATION`，不再各写一遍。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.store import store
from app.services import qc_access

SCOPE_RULE_CODE = "BRIDGE-MATERIAL-SCOPE-RULE"

#: 统一范围解释（读数列表、夜班 CSV 交接、质量标记核验共同引用的唯一写法）。
SCOPE_RULE_EXPLANATION = (
    "桥段资料筛选统一口径：关键词在模块首个可检索字段（读数为传感器编号）上做"
    "大小写不敏感包含匹配；状态按状态值精确匹配；字段筛选仅对列表字段中的同名字段"
    "做大小写不敏感包含匹配，空白字段按原查询口径视为不筛选；页码 page 与每页数量 "
    "size 接口不变。存在有效质检授权范围时（如质检范围 RQ32 仅批准东段），读数分页"
    "查询与夜班 CSV 资料交接采用同一份有效授权范围，质量标记的添加标记动作也按同一"
    "桥段资料查询范围核查目标读数。授权仅覆盖东段时，西段同名设备资料不能通过原有空"
    "筛选、字段筛选或按编号直取暴露；主管收回委派后该办理人不再持有有效范围，撤权"
    "以后的相同回执查询仍返回原决定且不得再次注册标记，旧客户端请求不能据此新开标记。"
)

#: 行内可直接表达桥段归属的字段（按优先级）。
SEGMENT_KEY_FIELDS = ("所属桥段", "安装桥段", "桥段", "段号")

#: 调用方身份的请求头别名（不同客户端/网关的习惯写法都收敛到同一办理人）。
ACTOR_HEADER_ALIASES = (
    "x-operator",
    "x-operator-id",
    "x-operator-name",
    "x-actor",
    "x-actor-id",
    "x-user",
    "x-user-id",
    "x-user-name",
    "x-username",
    "x-caller",
    "x-caller-id",
    "x-staff",
    "x-staff-id",
    "x-emp",
    "x-emp-id",
    "x-qc-operator",
)
ACTOR_QUERY_ALIASES = (
    "operator",
    "operator_id",
    "operator_name",
    "actor",
    "actor_id",
    "user",
    "user_id",
    "user_name",
    "username",
    "caller",
    "caller_id",
    "staff",
    "staff_id",
    "emp",
    "emp_id",
)
SCOPE_HEADER_ALIASES = ("x-qc-scope", "x-scope-code", "x-scope")
SCOPE_QUERY_ALIASES = ("scope", "scope_code", "qc_scope")


class ScopeDenied(PermissionError):
    """目标资料不在当前有效授权范围内，或办理人已无有效委派。"""

    def __init__(self, message: str, *, basis: str | None = None, status_code: int = 403):
        super().__init__(message)
        self.message = message
        self.basis = basis or message
        self.status_code = status_code


@dataclass(frozen=True)
class EffectiveScope:
    """一次请求实际采用的有效授权范围（查询、CSV、标记动作共用）。"""

    actor: str | None
    scope_code: str | None
    segments: tuple[str, ...]
    delegation_id: int | str | None = None
    active: bool = True
    source: str = "delegation"

    def allows_segment(self, segment: str | None) -> bool:
        """批准桥段按包含匹配（批准词「东段」可命中「东段 K1+200…」等段名）。"""
        if not self.active or not self.segments:
            return False
        text = str(segment or "")
        return any(part.strip() and part.strip() in text for part in self.segments)


def apply_query_filters(
    rows: list[dict[str, Any]],
    list_fields: list[str],
    *,
    filters: dict[str, str] | None = None,
    keyword: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """关键词 / 状态 / 字段筛选的统一管线，语义与原基类实现逐行一致。"""
    result = list(rows)
    for field, expected in (filters or {}).items():
        if field in list_fields:
            needle = str(expected).casefold()
            result = [
                row for row in result
                if needle in str(row.get(field, "")).casefold()
            ]
    if keyword and list_fields:
        needle = str(keyword).casefold()
        field = list_fields[0]
        result = [
            row for row in result
            if needle in str(row.get(field, "")).casefold()
        ]
    if status:
        result = [row for row in result if row.get("status") == status]
    return result


def raw_reading_segment(row: dict[str, Any]) -> str | None:
    """解析读数所属桥段：优先行内桥段字段，其次经传感器编号关联传感器安装桥段。"""
    for key in SEGMENT_KEY_FIELDS:
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    sensor_code = row.get("传感器编号")
    if sensor_code:
        for sensor in store.rows("sensor"):
            if str(sensor.get("传感器编号", "")) == str(sensor_code):
                segment = sensor.get("安装桥段")
                if segment:
                    return str(segment)
    return None


def row_segment(row: dict[str, Any], service: Any | None = None) -> str | None:
    """按服务声明的桥段钩子与通用字段解析一行资料的桥段归属。"""
    hook = getattr(service, "scope_segment", None) if service is not None else None
    if callable(hook):
        segment = hook(row)
        if segment:
            return str(segment)
    if service is not None and getattr(service, "MODULE", "") == "raw_reading":
        return raw_reading_segment(row)
    for key in SEGMENT_KEY_FIELDS:
        value = row.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def scope_allows_row(row: dict[str, Any], service: Any, scope: EffectiveScope | None) -> bool:
    if scope is None:
        return True
    return scope.allows_segment(row_segment(row, service))


def entry_visible(service: Any, entry: dict[str, Any] | None, scope: EffectiveScope | None) -> bool:
    """直取编号时的可见性判定；不受范围治理的模块或无 scope 时保持原行为。"""
    if entry is None:
        return False
    if scope is None or not getattr(service, "SCOPE_GOVERNED", False):
        return True
    return scope_allows_row(entry, service, scope)


def resolve_reading(ref: Any) -> dict[str, Any] | None:
    """按读数主键 id、登记编号或传感器编号定位一条原始读数。"""
    if ref is None:
        return None
    text = str(ref).strip()
    if not text:
        return None
    if text.isdigit():
        row = store.find("raw_reading", int(text))
        if row is not None:
            return row
    for key in ("登记编号", "传感器编号"):
        for row in store.rows("raw_reading"):
            if str(row.get(key, "")).strip() == text:
                return row
    for row in store.rows("raw_reading"):
        if str(row.get("id", "")) == text:
            return row
    return None


def ensure_reading_allowed(ref: Any, scope: EffectiveScope | None) -> dict[str, Any]:
    """添加标记前对目标读数做同一套桥段范围核查；不获准则抛出带拒用依据的异常。"""
    row = resolve_reading(ref)
    if row is None:
        raise ScopeDenied(
            f"原始读数 {ref} 不存在，无法核查标记",
            basis=f"读数编号 {ref} 在原始读数台账中无对应记录",
            status_code=404,
        )
    if scope is None:
        return row
    if not scope.active:
        basis = (
            f"办理人 {scope.actor or '未知'} 的质检委派已收回或不存在，"
            f"当前没有有效授权范围（{scope.scope_code or '未指定'}），不能添加质量标记"
        )
        raise ScopeDenied(basis, basis=basis, status_code=403)
    segment = raw_reading_segment(row)
    if not scope.allows_segment(segment):
        approved = "、".join(scope.segments) or "（无批准桥段）"
        basis = (
            f"读数 {row.get('登记编号') or ref} 所属桥段「{segment or '未标注'}」"
            f"不在有效授权范围 {scope.scope_code or '未指定'} 批准桥段（{approved}）内，"
            f"拒用该读数作为质量标记依据"
        )
        raise ScopeDenied(basis, basis=basis, status_code=403)
    return row


def resolve_actor(request: Any) -> str | None:
    """从请求头/查询参数解析办理人编号（ES4 等），兼容常见别名与 Bearer 标识。"""
    headers = getattr(request, "headers", None)
    if headers is not None:
        for name in ACTOR_HEADER_ALIASES:
            value = headers.get(name)
            if value and str(value).strip():
                return str(value).strip()
        authorization = headers.get("authorization")
        if authorization:
            scheme, _, token = str(authorization).partition(" ")
            if scheme.lower() == "bearer" and token.strip():
                return token.strip()
    query = getattr(request, "query_params", None)
    if query is not None:
        for name in ACTOR_QUERY_ALIASES:
            value = query.get(name)
            if value and str(value).strip():
                return str(value).strip()
    return None


def _scope_from_code(
    code: str | None,
    actor: str | None,
    *,
    active: bool,
    delegation_id: int | str | None = None,
    source: str,
) -> EffectiveScope:
    scope_row = qc_access.get_scope(code) if code else None
    segments = tuple(scope_row.get("segments") or []) if scope_row else ()
    return EffectiveScope(
        actor=actor,
        scope_code=code,
        segments=segments,
        delegation_id=delegation_id,
        active=active,
        source=source,
    )


def effective_scope_for_actor(actor: str | None, *, scope_code: str | None = None) -> EffectiveScope | None:
    """按办理人**当前**有效委派推导授权范围；撤权后得到 active=False 的空范围。"""
    actor = (actor or "").strip() or None
    if actor:
        delegation = qc_access.active_delegation(actor)
        if delegation is not None:
            return _scope_from_code(
                delegation["scope_code"],
                actor,
                active=True,
                delegation_id=delegation["id"],
                source="active-delegation",
            )
        code = scope_code
        if not code:
            latest = qc_access.latest_delegation(actor)
            if latest is not None:
                code = latest["scope_code"]
        return _scope_from_code(code, actor, active=False, source="delegation-revoked-or-missing")
    if scope_code:
        return _scope_from_code(scope_code, None, active=True, source="scope-code")
    return None


def resolve_scope(request: Any) -> EffectiveScope | None:
    """列表/CSV/动作入口统一调用：请求身份 → 当前有效委派 → RQ32 式范围。"""
    actor = resolve_actor(request)
    header_scope = None
    headers = getattr(request, "headers", None)
    if headers is not None:
        for name in SCOPE_HEADER_ALIASES:
            value = headers.get(name)
            if value and str(value).strip():
                header_scope = str(value).strip()
                break
    query_scope = None
    query = getattr(request, "query_params", None)
    if query is not None:
        for name in SCOPE_QUERY_ALIASES:
            value = query.get(name)
            if value and str(value).strip():
                query_scope = str(value).strip()
                break
    return effective_scope_for_actor(actor, scope_code=header_scope or query_scope)
