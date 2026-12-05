"""质检授权与回执台账（SQLite，持久化在 ``QC_DB``，默认 ``runtime/qc_workbench.sqlite3``）。

承载场景中的四类事实，全部以事务方式读写，风格与 ``app.dispatch_feature`` 一致：

- ``qc_scopes``：质检范围（如 RQ32）及其批准桥段（如仅 ``["东段"]``）；
- ``qc_delegations``：主管授予/收回的质检委派（ES4、继任 ES5）；
- ``handover_credentials``：夜班 CSV 资料交接已打印凭据及其办理结果；
- ``mark_applications``：质量标记申请/回执，状态统一为
  ``已确认`` / ``待移交`` / ``未受理``，保留经办人、读数、回执令牌与流转历史；
- ``qc_rejections``：对未获准读数/已撤权办理人的拒用依据台账。

撤权后回执查询仍只读返回原申请；重复提交相同申请编号走原记录回放，不再次注册标记。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

DEFAULT_DB = "runtime/qc_workbench.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS qc_scopes (
    code TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    segments TEXT NOT NULL DEFAULT '[]',
    approved_by TEXT,
    note TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS qc_delegations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    scope_code TEXT NOT NULL,
    granted_by TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    note TEXT,
    created_at REAL NOT NULL,
    revoked_at REAL,
    revoke_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_qc_deleg_actor ON qc_delegations(actor, status);
CREATE TABLE IF NOT EXISTS handover_credentials (
    code TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    scope_code TEXT NOT NULL,
    batch_ref TEXT,
    filters_snapshot TEXT,
    token TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'printed',
    created_at REAL NOT NULL,
    processed_by TEXT,
    processed_at REAL,
    conflict_reason TEXT
);
CREATE TABLE IF NOT EXISTS mark_applications (
    application_no TEXT PRIMARY KEY,
    flag_id INTEGER,
    reading_ref TEXT,
    reading_id INTEGER,
    segment TEXT,
    flag_type TEXT,
    reason TEXT,
    actor TEXT NOT NULL,
    scope_code TEXT,
    state TEXT NOT NULL,
    receipt_token TEXT,
    handler TEXT,
    handover_to TEXT,
    reject_reason TEXT,
    history TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    decided_at REAL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mark_app_actor ON mark_applications(actor, state);
CREATE TABLE IF NOT EXISTS qc_rejections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_no TEXT,
    actor TEXT,
    scope_code TEXT,
    target_ref TEXT,
    basis TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""

STATE_CONFIRMED = "已确认"
STATE_PENDING_HANDOVER = "待移交"
STATE_REJECTED = "未受理"
STATES = (STATE_CONFIRMED, STATE_PENDING_HANDOVER, STATE_REJECTED)


def db_path() -> Path:
    path = Path(os.environ.get("QC_DB", DEFAULT_DB))
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def database():
    conn = sqlite3.connect(db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            yield conn
    finally:
        conn.close()


def _scope_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["segments"] = json.loads(data.get("segments") or "[]")
    return data


def _application_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["history"] = json.loads(data.get("history") or "[]")
    return data


# ---------------------------------------------------------------- 质检范围

def put_scope(
    code: str,
    title: str | None = None,
    segments: list[str] | None = None,
    approved_by: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    with database() as conn:
        conn.execute(
            "INSERT INTO qc_scopes(code,title,segments,approved_by,note,created_at) "
            "VALUES (?,?,?,?,?,?) ON CONFLICT(code) DO UPDATE SET "
            "title=excluded.title, segments=excluded.segments, "
            "approved_by=excluded.approved_by, note=excluded.note",
            (
                code,
                title or f"质检范围 {code}",
                json.dumps(list(segments or []), ensure_ascii=False),
                approved_by,
                note,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM qc_scopes WHERE code=?", (code,)).fetchone()
        return _scope_dict(row)


def get_scope(code: str | None) -> dict[str, Any] | None:
    if not code:
        return None
    with database() as conn:
        row = conn.execute("SELECT * FROM qc_scopes WHERE code=?", (code,)).fetchone()
        return _scope_dict(row)


def list_scopes() -> list[dict[str, Any]]:
    with database() as conn:
        rows = conn.execute("SELECT * FROM qc_scopes ORDER BY code").fetchall()
        return [_scope_dict(row) for row in rows]


# ---------------------------------------------------------------- 委派

def grant_delegation(
    actor: str,
    scope_code: str,
    granted_by: str | None = None,
    note: str | None = None,
    *,
    delegation_id: int | None = None,
) -> dict[str, Any]:
    now = time.time()
    with database() as conn:
        if delegation_id is not None:
            conn.execute(
                "INSERT OR IGNORE INTO qc_delegations"
                "(id,actor,scope_code,granted_by,status,note,created_at) "
                "VALUES (?,?,?,?, 'active', ?, ?)",
                (delegation_id, actor, scope_code, granted_by, note, now),
            )
        else:
            cur = conn.execute(
                "INSERT INTO qc_delegations"
                "(actor,scope_code,granted_by,status,note,created_at) "
                "VALUES (?,?,?, 'active', ?, ?)",
                (actor, scope_code, granted_by, note, now),
            )
            delegation_id = cur.lastrowid
        row = conn.execute(
            "SELECT * FROM qc_delegations WHERE id=?", (delegation_id,)
        ).fetchone()
        return dict(row)


def active_delegation(actor: str | None) -> dict[str, Any] | None:
    if not actor:
        return None
    with database() as conn:
        row = conn.execute(
            "SELECT * FROM qc_delegations WHERE actor=? AND status='active' "
            "ORDER BY id DESC LIMIT 1",
            (actor,),
        ).fetchone()
        return dict(row) if row else None


def latest_delegation(actor: str) -> dict[str, Any] | None:
    with database() as conn:
        row = conn.execute(
            "SELECT * FROM qc_delegations WHERE actor=? ORDER BY id DESC LIMIT 1",
            (actor,),
        ).fetchone()
        return dict(row) if row else None


def list_delegations(actor: str | None = None) -> list[dict[str, Any]]:
    with database() as conn:
        if actor:
            rows = conn.execute(
                "SELECT * FROM qc_delegations WHERE actor=? ORDER BY id DESC", (actor,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM qc_delegations ORDER BY id DESC").fetchall()
        return [dict(row) for row in rows]


def revoke_delegation(
    *,
    delegation_id: int | None = None,
    actor: str | None = None,
    revoked_by: str | None = None,
    reason: str | None = None,
) -> dict[str, Any] | None:
    now = time.time()
    with database() as conn:
        if delegation_id is not None:
            row = conn.execute(
                "SELECT * FROM qc_delegations WHERE id=?", (delegation_id,)
            ).fetchone()
        elif actor:
            row = conn.execute(
                "SELECT * FROM qc_delegations WHERE actor=? AND status='active' "
                "ORDER BY id DESC LIMIT 1",
                (actor,),
            ).fetchone()
        else:
            return None
        if row is None:
            return None
        if row["status"] == "revoked":
            return dict(row)
        detail = reason or "主管收回质检委派"
        if revoked_by:
            detail = f"{detail}（收回人：{revoked_by}）"
        conn.execute(
            "UPDATE qc_delegations SET status='revoked', revoked_at=?, revoke_reason=? "
            "WHERE id=?",
            (now, detail, row["id"]),
        )
        updated = conn.execute(
            "SELECT * FROM qc_delegations WHERE id=?", (row["id"],)
        ).fetchone()
        return dict(updated)


# ---------------------------------------------------------------- 交接凭据

def create_credential(
    code: str,
    actor: str,
    scope_code: str,
    token: str,
    batch_ref: str | None = None,
    filters_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = time.time()
    with database() as conn:
        conn.execute(
            "INSERT INTO handover_credentials"
            "(code,actor,scope_code,batch_ref,filters_snapshot,token,status,created_at) "
            "VALUES (?,?,?,?,?,?, 'printed', ?) "
            "ON CONFLICT(code) DO UPDATE SET "
            "actor=excluded.actor, scope_code=excluded.scope_code, "
            "batch_ref=excluded.batch_ref, filters_snapshot=excluded.filters_snapshot, "
            "token=excluded.token",
            (
                code,
                actor,
                scope_code,
                batch_ref,
                json.dumps(filters_snapshot or {}, ensure_ascii=False),
                token,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM handover_credentials WHERE code=?", (code,)
        ).fetchone()
        return _credential_dict(row)


def _credential_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["filters_snapshot"] = json.loads(data.get("filters_snapshot") or "{}")
    return data


def get_credential(code: str) -> dict[str, Any] | None:
    with database() as conn:
        return _credential_dict(
            conn.execute(
                "SELECT * FROM handover_credentials WHERE code=?", (code,)
            ).fetchone()
        )


def list_credentials(actor: str | None = None) -> list[dict[str, Any]]:
    with database() as conn:
        if actor:
            rows = conn.execute(
                "SELECT * FROM handover_credentials WHERE actor=? ORDER BY created_at DESC",
                (actor,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM handover_credentials ORDER BY created_at DESC"
            ).fetchall()
        return [_credential_dict(row) for row in rows]


def mark_credential_processed(code: str, processor: str | None) -> dict[str, Any] | None:
    now = time.time()
    with database() as conn:
        conn.execute(
            "UPDATE handover_credentials SET status='processed', processed_by=?, "
            "processed_at=?, conflict_reason=NULL WHERE code=?",
            (processor, now, code),
        )
        return _credential_dict(
            conn.execute(
                "SELECT * FROM handover_credentials WHERE code=?", (code,)
            ).fetchone()
        )


def mark_credential_conflict(code: str, reason: str) -> dict[str, Any] | None:
    with database() as conn:
        conn.execute(
            "UPDATE handover_credentials SET status='conflict', conflict_reason=? "
            "WHERE code=?",
            (reason, code),
        )
        return _credential_dict(
            conn.execute(
                "SELECT * FROM handover_credentials WHERE code=?", (code,)
            ).fetchone()
        )


# ---------------------------------------------------------------- 标记申请/回执

def get_application(application_no: str) -> dict[str, Any] | None:
    with database() as conn:
        return _application_dict(
            conn.execute(
                "SELECT * FROM mark_applications WHERE application_no=?",
                (application_no,),
            ).fetchone()
        )


def list_applications(actor: str | None = None, state: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM mark_applications WHERE 1=1"
    params: list[Any] = []
    if actor:
        sql += " AND actor=?"
        params.append(actor)
    if state:
        sql += " AND state=?"
        params.append(state)
    sql += " ORDER BY created_at DESC"
    with database() as conn:
        rows = conn.execute(sql, params).fetchall()
        return [_application_dict(row) for row in rows]


def save_application(app: dict[str, Any]) -> dict[str, Any]:
    """整行 upsert（调用方先 get/修改 history 再保存，保证流转历史不丢）。"""
    now = time.time()
    app.setdefault("updated_at", now)
    app.setdefault("created_at", now)
    app.setdefault("history", [])
    with database() as conn:
        conn.execute(
            "INSERT INTO mark_applications("
            "application_no,flag_id,reading_ref,reading_id,segment,flag_type,reason,"
            "actor,scope_code,state,receipt_token,handler,handover_to,reject_reason,"
            "history,created_at,decided_at,updated_at) "
            "VALUES (:application_no,:flag_id,:reading_ref,:reading_id,:segment,"
            ":flag_type,:reason,:actor,:scope_code,:state,:receipt_token,:handler,"
            ":handover_to,:reject_reason,:history,:created_at,:decided_at,:updated_at) "
            "ON CONFLICT(application_no) DO UPDATE SET "
            "flag_id=excluded.flag_id, reading_ref=excluded.reading_ref, "
            "reading_id=excluded.reading_id, segment=excluded.segment, "
            "flag_type=excluded.flag_type, reason=excluded.reason, actor=excluded.actor, "
            "scope_code=excluded.scope_code, state=excluded.state, "
            "receipt_token=excluded.receipt_token, handler=excluded.handler, "
            "handover_to=excluded.handover_to, reject_reason=excluded.reject_reason, "
            "history=excluded.history, decided_at=excluded.decided_at, "
            "updated_at=excluded.updated_at",
            {
                **app,
                "history": json.dumps(app.get("history") or [], ensure_ascii=False),
            },
        )
    return get_application(app["application_no"])


def append_application_history(application_no: str, event: str, actor: str | None, note: str | None = None) -> dict[str, Any] | None:
    app = get_application(application_no)
    if app is None:
        return None
    app.setdefault("history", []).append(
        {"at": time.time(), "event": event, "actor": actor, "note": note}
    )
    app["updated_at"] = time.time()
    return save_application(app)


def record_rejection(
    *,
    basis: str,
    actor: str | None = None,
    scope_code: str | None = None,
    target_ref: str | None = None,
    application_no: str | None = None,
) -> dict[str, Any]:
    now = time.time()
    with database() as conn:
        cur = conn.execute(
            "INSERT INTO qc_rejections(application_no,actor,scope_code,target_ref,basis,created_at) "
            "VALUES (?,?,?,?,?,?)",
            (application_no, actor, scope_code, target_ref, basis, now),
        )
        rejection_id = cur.lastrowid
        row = conn.execute(
            "SELECT * FROM qc_rejections WHERE id=?", (rejection_id,)
        ).fetchone()
        return dict(row)


def list_rejections(actor: str | None = None) -> list[dict[str, Any]]:
    with database() as conn:
        if actor:
            rows = conn.execute(
                "SELECT * FROM qc_rejections WHERE actor=? ORDER BY id DESC", (actor,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM qc_rejections ORDER BY id DESC LIMIT 500"
            ).fetchall()
        return [dict(row) for row in rows]


# ---------------------------------------------------------------- 场景种子

def seed_scenario(
    flag_confirmed_id: int | None = None,
    flag_pending_id: int | None = None,
) -> None:
    """幂等写入 RQ32 叙事所需的范围/委派/凭据/申请（固定主键，重复执行不覆盖运行期状态）。"""
    now = time.time()
    with database() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO qc_scopes(code,title,segments,approved_by,note,created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                "RQ32",
                "质检范围 RQ32（东段批准）",
                json.dumps(["东段"], ensure_ascii=False),
                "主管（SUP-01）",
                "范围批准只覆盖东段；西段同名设备资料不在授权内",
                now,
            ),
        )
        conn.execute(
            "INSERT OR IGNORE INTO qc_delegations"
            "(id,actor,scope_code,granted_by,status,note,created_at) "
            "VALUES (1,'ES4','RQ32','主管（SUP-01）','active','夜班操作员质检委派',?)",
            (now,),
        )
        conn.execute(
            "INSERT OR IGNORE INTO qc_delegations"
            "(id,actor,scope_code,granted_by,status,note,created_at) "
            "VALUES (2,'ES5','RQ32','主管（SUP-01）','active','质检继任人委派（符合授权的接手人）',?)",
            (now,),
        )
        snapshot = {
            "module": "raw_reading",
            "keyword": None,
            "status": None,
            "field_filters": {},
            "scope_code": "RQ32",
            "approved_segments": ["东段"],
            "csv_columns": ["id", "传感器编号", "采集时刻", "数值", "单位", "登记编号",
                             "负责人", "生效版本", "备注说明", "status"],
        }
        conn.execute(
            "INSERT OR IGNORE INTO handover_credentials"
            "(code,actor,scope_code,batch_ref,filters_snapshot,token,status,created_at) "
            "VALUES ('HC-NIGHT-RQ32-ES4-001','ES4','RQ32','夜班CSV资料交接 raw_reading 2026-12-05',"
            "?,'hc-token-rq32-es4-001','printed',?)",
            (json.dumps(snapshot, ensure_ascii=False), now),
        )
        confirmed_history = [
            {"at": now - 7200, "event": "提交标记申请", "actor": "ES4",
             "note": "RQ32 东段夜班读数 RAW-RQ32-E-01 核查"},
            {"at": now - 7100, "event": "添加标记已确认（有效权限内）", "actor": "ES4",
             "note": f"质量标记记录 id={flag_confirmed_id}，经办人 ES4，读数 RAW-RQ32-E-01"},
        ]
        pending_history = [
            {"at": now - 1800, "event": "提交标记申请", "actor": "ES4",
             "note": "RAW-RQ32-E-02 振动波动，申请质量标记"},
            {"at": now - 600, "event": "委派被主管收回，申请转入待移交", "actor": "主管（SUP-01）",
             "note": "已提交但尚未获回执；按原申请 QC-APP-ES4-0007 查明办理去处，移交授权继任人 ES5"},
        ]
        rejected_history = [
            {"at": now - 900, "event": "提交标记申请", "actor": "ES4",
             "note": "尝试对同名西段设备读数 RAW-RQ32-W-01 添加标记"},
            {"at": now - 899, "event": "未受理：超出 RQ32 批准桥段", "actor": "bridge_scope",
             "note": "拒用依据已记入 qc_rejections"},
        ]
        applications = [
            (
                "QC-APP-ES4-0001", flag_confirmed_id, "RAW-RQ32-E-01", None, "东段",
                "数据有效确认", "RQ32 东段夜班读数核查无误，确认有效",
                "ES4", "RQ32", STATE_CONFIRMED, "rcpt-es4-0001-7f3a", "ES4", None, None,
                json.dumps(confirmed_history, ensure_ascii=False), now - 7200, now - 7100, now - 7100,
            ),
            (
                "QC-APP-ES4-0007", flag_pending_id, "RAW-RQ32-E-02", None, "东段",
                "位移波动待核", "东段 DX-02 振动值波动，提交质量标记但尚未获回执",
                "ES4", "RQ32", STATE_PENDING_HANDOVER, None, None, "质检继任岗 ES5（按原申请续办）",
                None, json.dumps(pending_history, ensure_ascii=False), now - 1800, None, now - 600,
            ),
            (
                "QC-APP-ES4-0009", None, "RAW-RQ32-W-01", None, "西段",
                "位移异常核查", "尝试核查西段同名设备 DX-01 读数",
                "ES4", "RQ32", STATE_REJECTED, None, None, None,
                "读数 RAW-RQ32-W-01 所属桥段「西段」不在质检范围 RQ32 批准桥段（东段）内，拒用该读数作为标记依据",
                json.dumps(rejected_history, ensure_ascii=False), now - 900, now - 899, now - 899,
            ),
        ]
        conn.executemany(
            "INSERT OR IGNORE INTO mark_applications("
            "application_no,flag_id,reading_ref,reading_id,segment,flag_type,reason,"
            "actor,scope_code,state,receipt_token,handler,handover_to,reject_reason,"
            "history,created_at,decided_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            applications,
        )
        conn.execute(
            "INSERT OR IGNORE INTO qc_rejections"
            "(id,application_no,actor,scope_code,target_ref,basis,created_at) "
            "VALUES (1,'QC-APP-ES4-0009','ES4','RQ32','RAW-RQ32-W-01',"
            "'读数 RAW-RQ32-W-01 属于西段，不在 RQ32 仅批准东段的授权范围内；"
            "空筛选与按编号直取均不得暴露西段同名设备资料',?)",
            (now - 899,),
        )
