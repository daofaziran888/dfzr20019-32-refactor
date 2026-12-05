"""RQ32 质检场景资料初始化：把叙事中的桥段、同名设备读数与既有质量标记
幂等写入通用模块台账（``app.store``），并写入质检授权台账（``qc_access``）。

- 按稳定业务编号（登记编号）去重，重复执行只补缺失扩展字段，不改写运行期状态；
- 不修改 ``app.seed.SEED_ROWS`` 的通用样例，保证既有契约与计数不受影响；
- 服务启动时由 ``app.main`` 调用一次；场景测试也可显式调用。
"""
from __future__ import annotations

from typing import Any

from app.store import store
from app.services import qc_access

SCOPE_CODE = "RQ32"
EAST_SEGMENT = "东段"
WEST_SEGMENT = "西段"
OPERATOR_ES4 = "ES4"
SUCCESSOR_ES5 = "ES5"
INSPECTOR = "核查员"
SUPERVISOR = "主管"

# 东段 / 西段桥梁分段（RQ32 只批准东段）。
BRIDGE_ROWS: list[dict[str, Any]] = [
    {
        "段号": "东段 K1+200~K3+800（RQ32 批准范围）",
        "起点桩号": "K1+200",
        "终点桩号": "K3+800",
        "结构类型": "简支梁",
        "登记编号": "BRG-RQ32-EAST",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "质检范围 RQ32 批准桥段（东段）",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "段号": "西段 K9+000~K11+500",
        "起点桩号": "K9+000",
        "终点桩号": "K11+500",
        "结构类型": "连续梁",
        "登记编号": "BRG-RQ32-WEST",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "RQ32 未批准桥段（西段）",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
]

# 东西段各有一台同名设备「主梁位移计 DX-01」，编号不同、桥段不同。
SENSOR_ROWS: list[dict[str, Any]] = [
    {
        "传感器编号": "DX-01-E",
        "安装桥段": EAST_SEGMENT,
        "测量类型": "主梁位移计 DX-01（同名设备）",
        "采样频率": "1Hz",
        "登记编号": "SENS-RQ32-DX01-E",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "东段同名设备 DX-01",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "传感器编号": "DX-01-W",
        "安装桥段": WEST_SEGMENT,
        "测量类型": "主梁位移计 DX-01（同名设备）",
        "采样频率": "1Hz",
        "登记编号": "SENS-RQ32-DX01-W",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "西段同名设备 DX-01（与东段同名）",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "传感器编号": "DX-02-E",
        "安装桥段": EAST_SEGMENT,
        "测量类型": "振动传感器 DX-02",
        "采样频率": "20Hz",
        "登记编号": "SENS-RQ32-DX02-E",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "东段振动设备",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "传感器编号": "DX-02-W",
        "安装桥段": WEST_SEGMENT,
        "测量类型": "振动传感器 DX-02",
        "采样频率": "20Hz",
        "登记编号": "SENS-RQ32-DX02-W",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "西段振动设备",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
]

# 夜班 CSV 交接的读数资料；额外的「所属桥段/设备名称」只用于范围规则，
# 不进入 LIST_FIELDS，因此 CSV 原有列与数值保持不变。
READING_ROWS: list[dict[str, Any]] = [
    {
        "传感器编号": "DX-01-E",
        "采集时刻": "2026-12-05 02:10:00",
        "数值": "1.23",
        "单位": "mm",
        "登记编号": "RAW-RQ32-E-01",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "夜班交接东段读数 DX-01",
        "所属桥段": EAST_SEGMENT,
        "设备名称": "主梁位移计 DX-01",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "传感器编号": "DX-02-E",
        "采集时刻": "2026-12-05 02:15:00",
        "数值": "8.7",
        "单位": "Hz",
        "登记编号": "RAW-RQ32-E-02",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "东段 DX-02 振动波动，待质量核查",
        "所属桥段": EAST_SEGMENT,
        "设备名称": "振动传感器 DX-02",
        "status": "待确认",
        "pending": True,
        "abnormal": True,
    },
    {
        "传感器编号": "DX-01-W",
        "采集时刻": "2026-12-05 02:10:00",
        "数值": "4.56",
        "单位": "mm",
        "登记编号": "RAW-RQ32-W-01",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "夜班交接西段同名设备读数 DX-01（RQ32 未授权）",
        "所属桥段": WEST_SEGMENT,
        "设备名称": "主梁位移计 DX-01",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "传感器编号": "DX-02-W",
        "采集时刻": "2026-12-05 02:15:00",
        "数值": "12.3",
        "单位": "Hz",
        "登记编号": "RAW-RQ32-W-02",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "西段振动读数（RQ32 未授权）",
        "所属桥段": WEST_SEGMENT,
        "设备名称": "振动传感器 DX-02",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
]

# 既有质量标记：一条已在有效权限下确认（经办人+读数明确），
# 一条 ES4 已提交但未获回执、待移交继任人续办。
QUALITY_FLAG_ROWS: list[dict[str, Any]] = [
    {
        "原始读数编号": "RAW-RQ32-E-01",
        "标记类型": "数据有效确认",
        "标记理由": "RQ32 东段夜班读数核查无误，确认有效",
        "标记人": OPERATOR_ES4,
        "登记编号": "QF-RQ32-0001",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "质检回执 QC-APP-ES4-0001",
        "status": "已确认",
        "pending": False,
        "abnormal": False,
    },
    {
        "原始读数编号": "RAW-RQ32-E-02",
        "标记类型": "位移波动待核",
        "标记理由": "东段 DX-02 振动值波动，提交质量标记但尚未获回执",
        "标记人": OPERATOR_ES4,
        "登记编号": "QF-RQ32-0007",
        "负责人": OPERATOR_ES4,
        "生效版本": "RQ32-v1",
        "备注说明": "原申请 QC-APP-ES4-0007，待移交授权继任人续办",
        "status": "待确认",
        "pending": True,
        "abnormal": True,
    },
]


def _upsert_row(module: str, key_field: str, row: dict[str, Any]) -> dict[str, Any]:
    """按稳定业务编号幂等写入；已存在则补齐场景扩展键，不覆盖业务状态。"""
    with store.edit(module):
        rows = store.rows(module)
        existing = next(
            (r for r in rows if str(r.get(key_field)) == str(row[key_field])),
            None,
        )
        if existing is not None:
            for key, value in row.items():
                existing.setdefault(key, value)
            return existing
        new_row = dict(row)
        new_row["id"] = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        rows.append(new_row)
        return new_row


def bootstrap_store_scenario() -> tuple[int | None, int | None]:
    for row in BRIDGE_ROWS:
        _upsert_row("bridge_seg", "登记编号", row)
    for row in SENSOR_ROWS:
        _upsert_row("sensor", "登记编号", row)
    for row in READING_ROWS:
        _upsert_row("raw_reading", "登记编号", row)
    confirmed_flag = _upsert_row("quality_flag", "登记编号", QUALITY_FLAG_ROWS[0])
    pending_flag = _upsert_row("quality_flag", "登记编号", QUALITY_FLAG_ROWS[1])
    return confirmed_flag.get("id"), pending_flag.get("id")


def bootstrap_scenario() -> None:
    """启动入口：先落通用台账场景资料，再落质检授权/回执台账。"""
    confirmed_id, pending_id = bootstrap_store_scenario()
    qc_access.seed_scenario(
        flag_confirmed_id=confirmed_id,
        flag_pending_id=pending_id,
    )
