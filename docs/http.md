# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| POST | /v1/intake | intakes 数组，每条含 return_id、received_on(YYYY-MM-DD) 与 query |
| GET | /v1/weekly-report?week=2026-W50 | 按渠道的接入三分类与两种覆盖率，可选 generation 过滤 |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。

## 接入登记与周报

`POST /v1/intake` 把每条退货描述按在线词典评估后归入三种互斥结果：

- `coded`：已给出正式原因代码，可直接路由仓库；
- `pending_packaging`：缺少包装状态或需澄清，仓库暂不能入库；
- `unsupported`：没有任何可支撑短语，无识别依据。

同一 `return_id` 只登记一次：重试不新增，词典换版也不改写它首次接入时归属的 generation 与版号。
响应把新登记放在 `accepted`、命中既有登记放在 `duplicates`，`registered` 只计新增条数。

`GET /v1/weekly-report` 按渠道统计该 ISO 周的全部接入（需要 publisher 的审计权限），并同时给出两种口径：

- `primary_coverage`（严格口径）：仅 `coded` 算已识别。包装追问没有可入库代码，不计入。
- `lenient_coverage`（宽口径）：`coded` 与 `pending_packaging` 都算已识别或处理中。

两种比率都能用同一组分桶 `counts` 手工复核；三分类计数之和恒等于该渠道接入总量。
带 `generation` 参数时只统计在该发布版本下接入的退货单。
