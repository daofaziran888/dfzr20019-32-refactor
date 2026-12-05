# 桥梁结构监测数据总线服务

接收各桥址传感器上报的位移、应变与振动数据，按桥梁分段和采集周期归集，将分析批次结果推送至第三方评估平台。

运行 `make setup` 安装依赖，`make run` 启动服务。OpenAPI 规范位于 `/openapi.json`，交互式接口文档位于 `/docs`。运行 `make test` 检查服务契约。

```sh
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/dispatch/jobs -H 'Content-Type: application/json' -d '{"reference":"RADIO-017","message":"发送排期"}'
curl -X POST http://127.0.0.1:8000/api/dispatch/claim -H 'Content-Type: application/json' -d '{"worker":"node-01"}'
curl http://127.0.0.1:8000/api/dispatch/jobs
```

用领取响应中的 `id` 与 `token` 向 `POST /api/dispatch/jobs/{id}/ack` 发送完成回执。租约有效期为 60 秒。重复投递相同编号及内容会返回原记录，编号冲突或租约失效返回 HTTP 409。数据保存在 `backend/runtime/`。`POST /api/intake/{模块}` 按各模块的字段契约登记资料。

## 桥段资料统一筛选与质检授权（RQ32 / ES4）

读数分页查询 `GET /api/raw_reading`、夜班 CSV 资料交接 `GET /api/raw_reading/export` 与质量标记「添加标记」动作 `POST /api/quality_flag/{id}/actions` 共用 `app/services/bridge_scope.py` 的同一条桥段资料筛选规则：关键词匹配首个列表字段（传感器编号，大小写不敏感包含）、状态精确匹配、同名字段包含筛选，空白字段按原口径视为不筛选，`page`/`size` 与 CSV 列和数值不变。统一范围解释见 `GET /api/qc/scope-rule`。

调用方身份通过 `X-Operator`（兼容 `X-Actor`/`X-User` 等别名或 `operator` 查询参数、动作体 `operator` 字段）传递；系统按该办理人**当前有效**的质检委派推导授权范围。启动时幂等播种叙事场景：质检范围 `RQ32` 仅批准「东段」，ES4 持有 RQ32 委派、继任 ES5 持有有效委派；东段读数 `RAW-RQ32-E-01/E-02`、西段同名设备读数 `RAW-RQ32-W-01/W-02`（同名设备 `DX-01`）；已确认回执 `QC-APP-ES4-0001`、待移交申请 `QC-APP-ES4-0007`、未受理申请 `QC-APP-ES4-0009`，以及 ES4 已打印的夜班交接凭据 `HC-NIGHT-RQ32-ES4-001`。

- 授权仅覆盖东段时，`GET /api/raw_reading`（含空筛选/关键词/字段筛选）、CSV 导出与 `GET /api/raw_reading/{id}` 只放行东段资料，西段同名设备不会经空筛选、字段筛选或直取编号暴露（直取范围外返回 404）；CSV 响应头 `X-Authorization-Scope`/`X-Scope-Segments` 标注本次范围。
- 质检办理接口（`/api/qc`）：`GET/POST /api/qc/scopes`、`GET/POST /api/qc/delegations`、`POST /api/qc/delegations/{id}/revoke`（主管收回委派）；`POST /api/qc/mark-applications` 提交标记申请（相同 `application_no` 回放原决定、不重复注册标记；越权读数或撤权后请求落为「未受理」并在 `GET /api/qc/rejections` 记录拒用依据）；`GET /api/qc/mark-applications/{no}` 与 `POST /api/qc/receipts/query` 查询「已确认/待移交/未受理」及办理去处；`POST /api/qc/mark-applications/{no}/takeover` 由授权继任人凭原有合法标记记录续办；`POST /api/qc/handover-credentials/{code}/process` 处理夜班交接凭据，签发委派已收回时返回 409 权限冲突。

`make test` 运行 `tests/test_api.py` 与 `tests/test_qc_scenario.py`（后者以临时台账覆盖上述完整叙事）。
