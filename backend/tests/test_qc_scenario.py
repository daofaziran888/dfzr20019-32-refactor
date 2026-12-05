"""RQ32 / ES4 质检授权与夜班 CSV 交接的端到端领域契约测试。

覆盖任务叙事的全部关键规则：
- 读数分页查询与夜班 CSV 共用同一条桥段资料筛选规则（关键词/状态/字段/空白口径不变）；
- RQ32 仅东段时，西段同名设备不能经空筛选、字段筛选或按编号直取暴露；
- 添加标记动作走同一范围，未获准读数被核查并记录拒用依据；
- 有效权限下确认的决定保留经办人与读数；撤权后相同回执查询回放原决定、不重复注册；
- 已提交未回执的申请可查「已确认/待移交/未受理」与办理去处，授权继任人可续办；
- ES4 已打印交接凭据在撤权后被核查员处理时发生权限冲突（409）；
- 撤权后的旧客户端新标记请求被拒绝。

运行：cd backend && .venv/bin/python -m unittest discover -s tests
"""
from __future__ import annotations

import asyncio
import csv
import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# 必须在导入 app.store / app.main 之前把台账指到临时目录，保证测试隔离。
_MODULE_TMP = tempfile.mkdtemp(prefix="qc-unittest-")
os.environ["WORKBENCH_DB"] = os.path.join(_MODULE_TMP, "workbench.sqlite3")
os.environ["QC_DB"] = os.path.join(_MODULE_TMP, "qc-module.sqlite3")

from starlette.datastructures import Headers, QueryParams  # noqa: E402

from app.store import store  # noqa: E402
from app.services import bridge_scope, qc_access, qc_workflow  # noqa: E402
from app.services.qc_bootstrap import bootstrap_scenario  # noqa: E402
from app.services.raw_reading import RawReadingService  # noqa: E402
from app.services.sensor import SensorService  # noqa: E402
from app.services.bridge_seg import BridgeSegService  # noqa: E402
from app.services.quality_flag import QualityFlagService  # noqa: E402
from app.routers import resource as resource_router  # noqa: E402
from app.routers.qc import scope_rule as scope_rule_endpoint  # noqa: E402

# 通用模块台账只初始化一次（场景资料幂等写入）。
bootstrap_scenario()

READING_E1 = "RAW-RQ32-E-01"
READING_E2 = "RAW-RQ32-E-02"
READING_W1 = "RAW-RQ32-W-01"
READING_W2 = "RAW-RQ32-W-02"
CONFIRMED_APP = "QC-APP-ES4-0001"
PENDING_APP = "QC-APP-ES4-0007"
REJECTED_APP = "QC-APP-ES4-0009"
CREDENTIAL = "HC-NIGHT-RQ32-ES4-001"


def _reading_id(code: str) -> int:
    return next(r["id"] for r in store.rows("raw_reading") if r["登记编号"] == code)


def _flag_id(code: str) -> int:
    return next(r["id"] for r in store.rows("quality_flag") if r["登记编号"] == code)


def _request(headers: dict | None = None, query: dict | None = None) -> SimpleNamespace:
    # Starlette 的 Headers 大小写不敏感，与真实请求行为一致。
    return SimpleNamespace(headers=Headers(headers or {}), query_params=QueryParams(query or {}))


class QcScenarioTests(unittest.TestCase):
    def setUp(self) -> None:
        # 每个用例使用全新的质检台账并重新播种 RQ32 初始状态，互不干扰。
        self.qc_dir = tempfile.mkdtemp(prefix="qc-case-")
        self.qc_db = os.path.join(self.qc_dir, "qc.sqlite3")
        self._env_patch = patch.dict(os.environ, {"QC_DB": self.qc_db})
        self._env_patch.start()
        qc_access.seed_scenario(
            flag_confirmed_id=_flag_id("QF-RQ32-0001"),
            flag_pending_id=_flag_id("QF-RQ32-0007"),
        )
        self.readings = RawReadingService()
        self.flags = QualityFlagService()
        self.es4_scope = bridge_scope.effective_scope_for_actor("ES4")

    def tearDown(self) -> None:
        self._env_patch.stop()

    # ------------------------------------------------------------ 筛选口径

    def test_01_unified_filter_keeps_original_keyword_status_field_semantics(self):
        items, total = self.readings.list_entries()
        self.assertEqual(total, 7)  # 3 条通用样例 + 4 条 RQ32 场景读数

        # 关键词仍只匹配首个 LIST_FIELDS（传感器编号），大小写不敏感包含。
        _, total_kw = self.readings.list_entries(keyword="DX-01")
        self.assertEqual(total_kw, 2)  # DX-01-E 与 DX-01-W
        _, total_kw_ci = self.readings.list_entries(keyword="dx-01-e")
        self.assertEqual(total_kw_ci, 1)

        # 状态精确匹配。
        _, total_status = self.readings.list_entries(status="已确认")
        self.assertEqual(total_status, 4)  # 通用 1 + 东段 2 + 西段 2 中的已确认 3

        # 同名字段包含筛选。
        items_f, total_f = self.readings.list_entries(filters={"登记编号": "RAW-RQ32-W"})
        self.assertEqual(total_f, 2)
        self.assertTrue(all("RAW-RQ32-W" in r["登记编号"] for r in items_f))

        # 分页口径不变。
        page2, page2_total = self.readings.list_entries(page=2, size=2)
        self.assertEqual(page2_total, 7)
        self.assertEqual(len(page2), 2)
        self.assertEqual(page2[0]["id"], 3)

        # 空白字段在路由层剔除，等价于不筛选（原查询口径）。
        blank_req = _request(query={"keyword": "", "status": "  ", "登记编号": "   "})
        self.assertEqual(resource_router.field_filters(self.readings, blank_req), {})
        filled_req = _request(query={"登记编号": "RAW-RQ32-E-01"})
        self.assertEqual(
            resource_router.field_filters(self.readings, filled_req),
            {"登记编号": "RAW-RQ32-E-01"},
        )

    def test_02_east_only_scope_blocks_west_via_empty_filter_field_and_id(self):
        self.assertEqual(self.es4_scope.scope_code, "RQ32")
        self.assertEqual(self.es4_scope.segments, ("东段",))
        self.assertTrue(self.es4_scope.active)

        # 原有空筛选 + 有效范围：只剩东段两条。
        items, total = self.readings.list_entries(filters={}, scope=self.es4_scope)
        self.assertEqual(total, 2)
        self.assertEqual({r["登记编号"] for r in items}, {READING_E1, READING_E2})

        # 字段筛选直取西段编号：与范围取交集后为空，不能暴露。
        _, total_w_field = self.readings.list_entries(
            filters={"登记编号": READING_W1}, scope=self.es4_scope
        )
        self.assertEqual(total_w_field, 0)

        # 关键词命中同名设备时，西段同名设备被范围规则剔除。
        items_kw, total_kw = self.readings.list_entries(keyword="DX-01", scope=self.es4_scope)
        self.assertEqual({r["登记编号"] for r in items_kw}, {READING_E1})

        # 按编号直取：西段返回 None（路由映射 404），东段正常可见。
        self.assertIsNone(self.readings.get_entry(_reading_id(READING_W1), scope=self.es4_scope))
        self.assertIsNone(self.readings.get_entry(_reading_id(READING_W2), scope=self.es4_scope))
        east = self.readings.get_entry(_reading_id(READING_E1), scope=self.es4_scope)
        self.assertIsNotNone(east)
        self.assertEqual(east["登记编号"], READING_E1)

        # 传感器/桥段模块同样套用范围。
        sensor_items, sensor_total = SensorService().list_entries(scope=self.es4_scope)
        self.assertEqual(
            {r["登记编号"] for r in sensor_items},
            {"SENS-RQ32-DX01-E", "SENS-RQ32-DX02-E"},
        )
        seg_items, seg_total = BridgeSegService().list_entries(scope=self.es4_scope)
        self.assertEqual({r["登记编号"] for r in seg_items}, {"BRG-RQ32-EAST"})

        # 无身份/无范围时保持原开放口径（接口输入输出不变）。
        _, open_total = self.readings.list_entries()
        self.assertEqual(open_total, 7)

    def test_03_csv_export_uses_same_scope_and_keeps_columns_and_values(self):
        headers = {"x-operator": "ES4"}
        req = _request(headers=headers, query={})
        response = resource_router.export_entries("raw_reading", req, None, None)
        self.assertEqual(response.headers["X-Authorization-Scope"], "RQ32")
        from urllib.parse import unquote
        self.assertEqual(unquote(response.headers["X-Scope-Segments"]), "东段")

        async def collect():
            parts = []
            async for chunk in response.body_iterator:
                parts.append(chunk if isinstance(chunk, str) else chunk.encode("utf-8").decode())
            return "".join(parts)

        text = asyncio.run(collect())
        reader = csv.reader(io.StringIO(text.lstrip("﻿")))
        rows = list(reader)
        self.assertEqual(
            rows[0],
            ["id", "传感器编号", "采集时刻", "数值", "单位", "登记编号",
             "负责人", "生效版本", "备注说明", "status"],
        )
        data = {row_dict["登记编号"]: row_dict for row in rows[1:]
                for row_dict in [dict(zip(rows[0], row))]}
        self.assertEqual(set(data), {READING_E1, READING_E2})
        # 对调用人可查看的读数，CSV 原有列及数值不变。
        self.assertEqual(data[READING_E1]["传感器编号"], "DX-01-E")
        self.assertEqual(data[READING_E1]["采集时刻"], "2026-12-05 02:10:00")
        self.assertEqual(data[READING_E1]["数值"], "1.23")
        self.assertEqual(data[READING_E1]["单位"], "mm")
        self.assertEqual(data[READING_E1]["status"], "已确认")

        # 匿名导出仍是全部 7 行；东段行的单元格与授权导出逐格一致。
        open_resp = resource_router.export_entries("raw_reading", _request(), None, None)

        async def collect_open():
            parts = []
            async for chunk in open_resp.body_iterator:
                parts.append(chunk if isinstance(chunk, str) else chunk.encode().decode())
            return "".join(parts)

        open_rows = list(csv.reader(io.StringIO(asyncio.run(collect_open()).lstrip("﻿"))))
        open_data = {
            row_dict["登记编号"]: row_dict
            for row in open_rows[1:]
            for row_dict in [dict(zip(open_rows[0], row))]
        }
        self.assertEqual(len(open_data), 7)
        for column in rows[0]:
            self.assertEqual(data[READING_E1][column], open_data[READING_E1][column])

    # ------------------------------------------------------------ 标记与拒用

    def test_04_add_flag_action_checks_scope_and_records_rejection_basis(self):
        west_flag, missing = self.flags.create_entry({
            "原始读数编号": READING_W1,
            "标记类型": "越权核查",
            "标记理由": "试图标记西段同名设备",
            "标记人": "ES4",
        })
        self.assertFalse(missing)
        result, message = self.flags.run_action(
            west_flag["id"], "添加标记", scope=self.es4_scope
        )
        self.assertIsNone(result)
        self.assertIn("拒用依据", message)
        self.assertIn("西段", message)
        # 被拒动作不得改变标记状态。
        self.assertEqual(store.find("quality_flag", west_flag["id"])["status"], "草稿")

        rejections = qc_access.list_rejections(actor="ES4")
        self.assertTrue(any(r["target_ref"] == READING_W1 and "西段" in r["basis"]
                            for r in rejections))
        denied_app = qc_access.get_application(f"QC-ACTION-FLAG-{west_flag['id']}")
        self.assertIsNotNone(denied_app)
        self.assertEqual(denied_app["state"], qc_access.STATE_REJECTED)

        # 东段读数的添加标记动作正常确认。
        east_flag, _ = self.flags.create_entry({
            "原始读数编号": READING_E1,
            "标记类型": "质量核查",
            "标记理由": "东段正常核查",
            "标记人": "ES4",
        })
        confirmed, ok_message = self.flags.run_action(
            east_flag["id"], "添加标记", scope=self.es4_scope
        )
        self.assertIsNotNone(confirmed)
        self.assertEqual(confirmed["status"], "已确认")
        self.assertIn("已添加标记", ok_message)

    # ------------------------------------------------------------ 撤权与回执

    def test_05_revocation_keeps_confirmed_decision_and_replays_receipt_without_duplicate(self):
        confirmed = qc_workflow.query_application(CONFIRMED_APP)
        self.assertEqual(confirmed["state"], qc_access.STATE_CONFIRMED)
        self.assertEqual(confirmed["handler"], "ES4")
        self.assertEqual(confirmed["reading_ref"], READING_E1)
        self.assertEqual(confirmed["flag_id"], _flag_id("QF-RQ32-0001"))

        receipt = qc_workflow.query_receipt(CONFIRMED_APP, "rcpt-es4-0001-7f3a")
        self.assertTrue(receipt["confirmed"])

        # 主管收回 ES4 委派。
        revoked = qc_access.revoke_delegation(
            actor="ES4", revoked_by="主管（SUP-01）", reason="质检委派到期收回"
        )
        self.assertEqual(revoked["status"], "revoked")
        revoked_scope = bridge_scope.effective_scope_for_actor("ES4")
        self.assertFalse(revoked_scope.active)

        # 撤权后相同回执查询仍被接受，原决定（经办人+读数）清晰可查。
        after = qc_workflow.query_application(CONFIRMED_APP)
        self.assertEqual(after["state"], qc_access.STATE_CONFIRMED)
        self.assertEqual(after["handler"], "ES4")
        self.assertEqual(after["reading_ref"], READING_E1)

        flag_count_before = len(store.rows("quality_flag"))
        replay = qc_workflow.submit_mark_application(
            actor="ES4",
            application_no=CONFIRMED_APP,
            reading_ref=READING_E1,
            flag_type="数据有效确认",
            reason="重复回执查询",
        )
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["application"]["state"], qc_access.STATE_CONFIRMED)
        self.assertEqual(len(store.rows("quality_flag")), flag_count_before)

        # 撤权后旧客户端拿着新申请请求开新标记：拒绝并登记未受理/拒用依据。
        with self.assertRaises(qc_workflow.QcWorkflowError) as ctx:
            qc_workflow.submit_mark_application(
                actor="ES4",
                application_no="QC-APP-STALE-AFTER-REVOKE",
                reading_ref=READING_E1,
                flag_type="旧客户端重试",
                reason="撤权到达前排队的请求",
            )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(
            qc_access.get_application("QC-APP-STALE-AFTER-REVOKE")["state"],
            qc_access.STATE_REJECTED,
        )
        self.assertEqual(len(store.rows("quality_flag")), flag_count_before)

        # ES4 能按办理人列出三种状态。
        states = {a["state"] for a in qc_access.list_applications(actor="ES4")}
        self.assertIn(qc_access.STATE_CONFIRMED, states)
        self.assertIn(qc_access.STATE_PENDING_HANDOVER, states)
        self.assertIn(qc_access.STATE_REJECTED, states)

    # ------------------------------------------------------------ 待移交与续办

    def test_06_pending_application_traceable_and_authorized_successor_takes_over(self):
        pending = qc_workflow.query_application(PENDING_APP)
        self.assertEqual(pending["state"], qc_access.STATE_PENDING_HANDOVER)
        self.assertIn("ES5", pending["handover_to"])
        self.assertTrue(pending["history"])

        # 无有效委派的继任人不能接手。
        with self.assertRaises(qc_workflow.QcWorkflowError) as ctx:
            qc_workflow.takeover_application(PENDING_APP, "ES9")
        self.assertEqual(ctx.exception.status_code, 403)

        # 未受理申请不能续办。
        with self.assertRaises(qc_workflow.QcWorkflowError) as ctx_rej:
            qc_workflow.takeover_application(REJECTED_APP, "ES5")
        self.assertEqual(ctx_rej.exception.status_code, 409)

        # 符合授权的继任人 ES5 凭原申请与既有合法记录接手。
        result = qc_workflow.takeover_application(PENDING_APP, "ES5")
        self.assertFalse(result["replayed"])
        app = result["application"]
        self.assertEqual(app["state"], qc_access.STATE_CONFIRMED)
        self.assertEqual(app["handler"], "ES5")
        self.assertEqual(app["actor"], "ES4")  # 原经办人保留
        self.assertEqual(store.find("quality_flag", _flag_id("QF-RQ32-0007"))["status"], "已确认")

        # 重复接手幂等返回，不重复注册。
        again = qc_workflow.takeover_application(PENDING_APP, "ES5")
        self.assertTrue(again["replayed"])
        self.assertEqual(again["application"]["state"], qc_access.STATE_CONFIRMED)

    # ------------------------------------------------------------ 交接凭据冲突

    def test_07_printed_handover_credential_conflicts_after_revocation(self):
        # 委派有效时核查员可正常处理凭据。
        ok = qc_workflow.process_handover_credential(CREDENTIAL, "核查员")
        self.assertTrue(ok["ok"])
        self.assertEqual(qc_access.get_credential(CREDENTIAL)["status"], "processed")

    def test_08_credential_processing_raises_conflict_when_issuer_revoked(self):
        qc_access.revoke_delegation(actor="ES4", revoked_by="主管", reason="收回 ES4 质检委派")
        with self.assertRaises(qc_workflow.QcWorkflowError) as ctx:
            qc_workflow.process_handover_credential(CREDENTIAL, "核查员")
        self.assertEqual(ctx.exception.status_code, 409)
        credential = ctx.exception.extra["credential"]
        self.assertEqual(credential["status"], "conflict")
        self.assertIn("权限冲突", credential["conflict_reason"])
        self.assertIn("ES4", credential["conflict_reason"])

        with self.assertRaises(qc_workflow.QcWorkflowError) as missing:
            qc_workflow.process_handover_credential("HC-NOPE", "核查员")
        self.assertEqual(missing.exception.status_code, 404)

    # ------------------------------------------------------------ 统一解释

    def test_09_scope_rule_has_single_unified_wording_and_actor_aliases(self):
        payload = scope_rule_endpoint()
        self.assertEqual(payload["rule_code"], "BRIDGE-MATERIAL-SCOPE-RULE")
        self.assertIs(payload["explanation"], bridge_scope.SCOPE_RULE_EXPLANATION)
        for keyword in ("RQ32", "东段", "西段", "CSV", "回执", "空白", "page", "size"):
            self.assertIn(keyword, payload["explanation"])
        self.assertIn("GET /api/raw_reading/export", payload["used_by"][1])

        actor = bridge_scope.resolve_actor(_request(headers={"x-operator": "ES4"}))
        self.assertEqual(actor, "ES4")
        actor_q = bridge_scope.resolve_actor(_request(query={"operator": "ES4"}))
        self.assertEqual(actor_q, "ES4")
        scope = bridge_scope.resolve_scope(_request(headers={"X-Operator": "ES4"}))
        self.assertEqual(scope.scope_code, "RQ32")
        self.assertEqual(scope.segments, ("东段",))


if __name__ == "__main__":
    unittest.main(verbosity=2)
