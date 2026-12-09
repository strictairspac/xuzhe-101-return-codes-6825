# 栈羽售后·渠道退货原因改写

栈羽家居的四名售后值班员从网店、电话和柜台收到措辞不一的退货描述。值班员要先判渠道术语，再按是否已拆封和可见损伤分流仓库质检，避免把原因相近但处理方式不同的退货统一登记。

交接结果为带具体短语出处、包装追问和仓库去向的正式退货原因代码。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
python3 -m app --role viewer intake examples/intakes.json
python3 -m app weekly-report 2026-W50
python3 -I benchmarks/load_check.py --docs 2000
python3 -m unittest
```

正常样例首条结果为 `RT-BREAK`。异常样例结果为空或需澄清。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 业务流程

- 售后接入当天的网店和电话工单。
- 查询柜台术语并核对改写范围。
- 包装状态不清时向客户补问。
- 取样复核新词条的含义和原代码。
- 发布负责人签发版本。
- 仓库按最新路由接收包裹。

### 接入三分类与覆盖率口径

每条接入描述归入互斥的三类：`coded`（已给原因代码，可入库）、`pending_packaging`
（包装追问，仓库暂不能入库）、`unsupported`（无依据）。周报按渠道统计全部接入并给出两种口径：

- 严格口径（主覆盖率）：只有 `coded` 算已识别，包装追问不计入——因此题面 12000 条中
  4800 条给码，主覆盖率是 40%，并非九成；
- 宽口径：把包装追问也算作已识别或处理中，4800+3600 对应 70%，同样到不了九成。

同一退货单只计一次：重试不新增，词典换版也保留它首次接入时的版本归因。性能与内存基准见
[性能与内存基准](docs/performance.md)。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19800，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  intake.py          接入三分类登记、按退货单去重与渠道周报（两种覆盖率口径）
  journal.py         幂等回执和审计事件
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    terms.py         查询和写入共用的业务规则
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询、接入登记和上线操作 JSON
benchmarks/          五万目录、48 并发的时延与内存基准（不进 unittest）
docs/                HTTP 合约、发布运行说明和性能基准
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
