# Agent Support

接手开发请先看 [开发交接文档](HANDOFF.md)，其中包含当前实现、演示验收步骤和下一阶段建议。

公共雨伞智能客服演示项目。当前包含 React H5、签名用户入口与 HttpOnly 会话、FastAPI SSE、SQLite 会话持久化、历史会话切换、独立的模拟公共雨伞业务服务、可切换的 OpenAI-Compatible Model Gateway、LangGraph Agent、安全 Tool Executor、长短期记忆、上下文压缩、轮次 Trace 与自动评测。还伞失败、计费问题和附近网点三种流程的数据都通过白名单工具查询，不在前端或模型中编造订单事实。

## Docker Compose 一键启动

服务器或已安装 Docker 的本机可以直接启动完整环境：

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
python3 scripts/smoke_test.py http://127.0.0.1
```

默认通过 `http://127.0.0.1` 访问 H5。只对宿主机发布 `WEB_PORT`（默认 80）；FastAPI 和模拟业务 API 仅在 Compose 内部网络开放。SQLite 数据保存在 `agent-support_api-data` 命名卷中，容器更新不会删除聊天、记忆和 Trace 数据。

默认的 `APP_ENVIRONMENT=demo` 与 `MODEL_PROVIDER=fake` 用于无外部密钥的完整演示。每个浏览器会获得独立的签名演示会话，不再共享聊天历史。切换到真实服务时，将 `APP_ENVIRONMENT` 改为 `production`，并配置 OpenAI-Compatible 模型；应用会拒绝生产模式下的 Fake Model、未启用鉴权、默认鉴权密钥或非 Secure Cookie。

生产或公网演示前，应修改 `.env` 中的 `APP_BUSINESS_INTERNAL_TOKEN` 和 `APP_AUTH_SECRET`：

```bash
openssl rand -hex 32
```

将生成值写入 `.env` 后重新执行 `docker compose up -d`。容器配置包含健康检查、自动重启、Nginx SSE 反向代理、API 基础限流和单容器最多 30MB 的 JSON 日志轮转。

### 用户身份入口

真实业务链路不接受 H5 自报的用户 ID。小程序先向业务后端申请客服入口，再由业务网关使用服务端密钥签发 5 分钟有效的 `launch_token`；密钥不会放进小程序。Token 位于 URL Fragment，不会发送给 Nginx 或写入访问日志；H5 首次打开后将其兑换为 HttpOnly 会话 Cookie，并立即从地址栏移除。生成一条联调用的签名链接：

```bash
docker compose exec api python -m app.auth_cli \
  --base-url http://127.0.0.1 \
  --user-id customer-1001 \
  --display-name 小杨
```

生产环境还必须设置：

```text
APP_ENVIRONMENT=production
APP_AUTH_REQUIRED=true
APP_AUTH_COOKIE_SECURE=true
APP_AUTH_SECRET=<独立随机密钥>
```

演示环境可以通过 `?demo_profile=demo-return-user`、`demo-billing-user` 或 `demo-nearby-user` 切换模拟业务档案；参数兑换会话后同样会从地址栏移除。

如果服务器无法访问 Docker Hub，可在 `.env` 中覆盖基础镜像地址；Dockerfile 默认值仍保持官方镜像：

```text
PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim
NODE_IMAGE=docker.m.daocloud.io/library/node:22-alpine
NGINX_IMAGE=docker.m.daocloud.io/library/nginx:1.27-alpine
PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple
```

停止服务但保留数据：

```bash
docker compose down
```

不要在需要保留演示数据时执行 `docker compose down -v`。

## 雨伞运营台

客服概览、调用链 Trace 和客服质量使用独立的 React 管理端。模板来源与许可证见 `apps/admin/THIRD_PARTY_LICENSES.txt`。

首次使用时，用 `openssl rand -hex 32` 生成管理员令牌，将它填入根目录 `.env` 的 `APP_ADMIN_TOKEN`。

```bash
docker compose --profile admin up -d --build
docker compose exec api python -m app.evals --save
```

打开 [本机运营台](http://127.0.0.1:8081)，输入该令牌。管理端默认只绑定回环地址，客户 H5 的 Nginx 拒绝转发管理 API。令牌保留在当前页面内存中，刷新整个页面会要求重新登录。

本地开发时，使用 `--env-file ../../.env` 启动 API，在 `apps/admin` 执行 `npm ci` 和 `npm run dev`，访问 [Vite 运营台](http://127.0.0.1:5174)。在 `services/api` 运行 `uv run python -m app.evals --save` 可生成实际的离线评测批次。评测进程使用与 API 相同的 `APP_DATABASE_PATH`，业务地址和内部令牌使用本机 mock-business 或专用测试环境的值。

验收流程

1. 在 H5 分别发送“附近哪里可以还伞？”和“我对最近一笔订单的计费有疑问”，返回后台刷新「客服概览」，核对轮次和场景分布。
2. 点击场景进入调用链列表，打开一条记录，核对工具和模型调用、耗时、Token 与上下文摘要状态。
3. 在「客服质量」打开刚保存的批次，核对预期行为和实际调用，打开「只看失败」筛选结果。
4. 退出后台并输入错误令牌，确认无法读取数据。

P95 用已记录耗时的结束轮次计算。失败率和降级率以已结束轮次为分母。评测通过率对应离线 Agent 回归用例，客户解决率和满意度需要单独的反馈数据。

### 完整客服回复评测

在 API 服务目录运行下列命令。使用与本地运营台相同的 `APP_DATABASE_PATH` 保存批次。评测可能创建模拟工单，业务服务须为 mock-business 或专用测试环境。非本地测试业务地址通过 `--business-base-url` 明确指定。

```bash
# 完整走一遍 H5 客服流式链路，使用 Fake Model
uv run python -m app.evals --full-reply --save

# 用后端 .env 的真实模型验证单条模拟计费用例，会调用模型供应商
uv run python -m app.evals --full-reply --live-model --env-file ../../.env \
  --case billing-refund-request --save
```

打开「客服质量」，选择「完整客服回复」批次，并展开「查看答复与 Trace」。评测记录路由和工具状态、模型兜底原因、最终文字以及独立的 Trace 快照。规则检查会标记金额与账单卡片不符、声称已退款或改账及用例要求的关键要素缺失。旧命令 `uv run python -m app.evals --save` 仍生成 Agent 规则批次。评测对话和 Trace 使用临时数据库，汇总不会进入客服运营指标。

## 本地启动

### 1. 模拟公共雨伞业务服务

```bash
cd services/mock-business
uv sync
MOCK_BUSINESS_DATABASE_PATH=data/maintenance.sqlite3 uv run uvicorn app.main:app --host 127.0.0.1 --port 8010 --reload
```

业务服务地址：`http://127.0.0.1:8010`

接口文档：`http://127.0.0.1:8010/docs`

固定演示用户：

- `demo-user`：H5 默认用户，具有进行中的租借和计费记录。
- `demo-return-user`：还伞失败场景，目标网点在线但空位为 0。
- `demo-billing-user`：计费争议场景，具有可解释的基础费用和超时费用。
- `demo-nearby-user`：附近网点查询场景。

### 2. FastAPI 客服后端

打开另一个终端：

```bash
cd services/api
uv sync
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

后端地址：`http://127.0.0.1:8000`

健康检查：`http://127.0.0.1:8000/health`

客服后端通过 `APP_BUSINESS_BASE_URL` 和 `APP_BUSINESS_INTERNAL_TOKEN` 调用业务服务，默认值可直接用于本地开发。

Model Gateway 默认使用 `MODEL_PROVIDER=fake`，不需要外部 API Key。Fake Provider 仍会经过统一的模型流式接口，并记录模型调用、Token 估算、耗时和状态。

Agent 使用 LangGraph 编排场景识别、工具规划、执行、结果组装和安全降级。服务端按当前登录身份查询租借、订单、计费、设备、网点和工单，在相应流程中登记报修、建单或提交工单反馈。模型不能提供或覆盖当前用户 ID，也没有结束订单、改账或退款工具。每轮最多调用 `AGENT_MAX_TOOL_CALLS` 次工具，默认值为 6。

记忆层将数据分成两部分：

- 会话短期记忆：前端和历史接口始终展示完整消息，模型只接收最近 `MEMORY_RECENT_MESSAGE_LIMIT` 条消息和最多 `MEMORY_SUMMARY_MAX_CHARS` 字的滚动摘要。
- 用户长期记忆：只保存用户明确提供的称呼、常用网点、回复风格和回复语言，并按当前用户跨会话读取。订单、金额、租借状态和网点库存不会写入长期记忆；手机号、银行卡等敏感信息不会被提取。

查看或清除当前演示用户的长期记忆：

```bash
curl -c /tmp/agent-support-cookie -X POST \
  -H 'Content-Type: application/json' \
  -d '{"client_id":"curl-client-001","profile":"demo-user"}' \
  http://127.0.0.1:8000/api/v1/auth/demo-session
curl -b /tmp/agent-support-cookie http://127.0.0.1:8000/api/v1/memories
curl -b /tmp/agent-support-cookie -X DELETE http://127.0.0.1:8000/api/v1/memories
```

### 可观测性

每轮 SSE 对话都会生成 `traceId`，并通过同一个 `request_id` 关联 Agent 场景、上下文使用情况、Tool Span、Model Span、Token、耗时和安全降级状态。部署环境通过运营台查看完整 Trace。仅在未配置管理员令牌的本地 `development` 环境可直接查看当前用户的 Trace。

```bash
curl http://127.0.0.1:8000/api/v1/observability/summary
curl http://127.0.0.1:8000/api/v1/observability/traces
curl http://127.0.0.1:8000/api/v1/observability/traces/{trace_id}
```

汇总指标包括对话轮数、平均耗时、工具成功率、模型失败率、安全降级次数和累计 Token。详细 Trace 会列出每个工具与模型调用的状态、错误码和耗时。

### Agent 自动评测

先启动模拟业务服务，然后在 `services/api` 执行：

```bash
uv run python -m app.evals
```

评测集位于 `services/api/evals/support_cases.json`，当前覆盖还伞失败、退款诉求、附近网点、未知意图、提示注入和用户偏好更新。任一场景、必需工具、禁用工具或关键安全文案不符合预期时，命令会以非零状态退出。

如需接入 OpenAI 或支持 Chat Completions 协议的兼容服务，在仓库根目录复制配置：

```bash
cp .env.example .env
```

然后设置：

```text
MODEL_PROVIDER=openai
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_API_KEY=your-api-key
OPENAI_MODEL=your-model-name
```

从 `services/api` 启动时加载根目录配置：

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --env-file ../../.env
```

`OPENAI_BASE_URL` 可以替换成其他兼容服务地址；API Key 只保存在被 Git 忽略的 `.env` 中。

### 3. React H5

打开另一个终端：

```bash
cd apps/web
npm install
npm run dev -- --host 127.0.0.1
```

前端地址：`http://127.0.0.1:5173`

Vite 会把 `/api` 请求代理到本机 `8000` 端口。

### 三个长链路客服 Demo

本地 Vite H5 顶部的「场景演示」可切换三个独立的模拟身份。打开新会话，点该身份的快捷提问。每个身份只会读取自己的订单或扫码记录。使用本地 Compose 演示时，把表中链接的端口换为自己的 WEB_PORT（默认 80）。

| 演示 | 提问 | 核验结果 |
| --- | --- | --- |
| [还伞后继续计费](http://127.0.0.1:5173/?demo_profile=demo-return-fee-user) | 我伞还了，设备怎么还在计费？ | 核对在途订单和归还确认，多轮澄清后可提交归还核查 |
| [疑似重复扣款](http://127.0.0.1:5173/?demo_profile=demo-duplicate-payment-user) | 这笔订单怎么显示扣了两次？ | 3 次只读查询，区分一笔 ¥3.00 实扣和已撤销的预授权 |
| [有伞却借不出](http://127.0.0.1:5173/?demo_profile=demo-borrow-failure-user) | 科技园 A 口显示有伞，为什么扫码借不出来？ | 核对设备与开锁记录，登记待检修并推荐可借网点 |

还伞计费可验证以下几种情况。

- 在途订单没有设备归还记录。客户确认「伞已留在伞桩」，输入「科技园西门」和「大概 18 点左右」。客服会说明所查网点当前离线，用户提供的时间作为核查线索。点「提交核查」才创建工单。选择「伞还在我手上」会收到继续归还的指引。
- 设备已记录归还，订单仍在进行中。使用 [已确认归还的模拟身份](http://127.0.0.1:5173/?demo_profile=demo-return-user) 输入相同问题，可看到设备已在 08:50 确认归还。此时可以提交核查，无需再次提供归还时间。
- 用户反馈订单已经结束但费用不对。在 [已还伞仍计费](http://127.0.0.1:5173/?demo_profile=demo-return-fee-user) 新建会话，输入「订单已结束，为什么还伞后还有计费？」。客服核对设备归还、实际关单和支付流水后提供复核。同一用户与订单的重复确认返回同一工单号。

运营台「调用链 Trace」展示每次查询的触发理由、模型规划轮数和结果。真实模型最多规划两次、生成一次答复，总计最多六次只读查询。工具参数由当前登录身份和已核验对象绑定。规划不符合白名单时走规则补查，答复中的时间、金额和处理状态必须与核验文本一致。

### 第一期业务核验与防误操作

在本地 H5 切换到表中的演示身份，每个用例新建会话。运营台「调用链 Trace」可以查看本轮工具和提交结果。

| 身份 | 操作 | 应看到的结果 |
| --- | --- | --- |
| [计费用户](http://127.0.0.1:5173/?demo_profile=demo-billing-user) | 连发两次「我不需要退款，只想知道这笔账单怎么算的」 | 只显示 ¥3.00 的账单与明细，不创建工单 |
| 计费用户 | 发送「费用不对，我要退款」，点「先不提交」，再发「申请复核这笔费用」并点「提交复核」 | 取消后旧卡片失效。明确提交后才显示工单号，再发「确认提交费用复核」复用原工单号 |
| 计费用户 | 同一会话打开两个标签页，在一页取消，回另一页点击旧卡片 | 提示会话已更新，刷新最新历史，旧操作不执行 |
| 计费用户 | 「我伞还了，设备怎么还在计费？」→「页面仍在计费」→「US202611160083」 | 查到本人该单已结束，给出刷新和费用核对指引 |
| [默认用户](http://127.0.0.1:5173/?demo_profile=demo-user) | 「我在科技园西门，伞插不进去，怎么还伞？」 | 识别西门离线，按实际还伞位置找可还空位。提及需要工单时会先展示确认卡 |
| 默认用户 | 「附近哪里能借？」→「科技园西门」 | 使用所选地标查询可借网点。若只说「附近有网点吗」，先选择借伞或还伞 |
| 默认用户 | 「科技园 A 口扫码失败，提示我有未结束的订单」 | 核对在途订单，Trace 显示「未登记设备故障」，维修上报人数不变 |
| [归还核查用户](http://127.0.0.1:5173/?demo_profile=demo-return-fee-user) | 提交核查前选择「先不提交」，再输入「确认提交归还核查」 | 旧确认已失效，不创建工单 |

H5 点击卡片会附带原消息 ID。服务端检查会话内最新消息，再从服务端保存的卡片读取订单、网点及确认内容。普通计费复核会重新读取账单，金额或订单状态发生变化时需重新确认。业务答复先核对模型输出，再分段发送，防止错误金额或未执行的操作进入正文及历史。可在 `services/api` 运行 `.venv/bin/python -m pytest tests/test_customer_safety.py` 验证错误金额、重复确认与过期卡片。

网点定位使用用户提供或确认的网点、地标和桶身编号。工单和设备维修记录分别保存在模拟业务 SQLite 库，配置 `MOCK_BUSINESS_DATABASE_PATH` 后重启仍可查询。Compose 默认挂载持久卷。未配置路径的临时测试实例使用内存库。

### 第二阶段　多轮任务与工单跟进

H5 仍只传用户身份和对话内容。每次发消息时，FastAPI 先加载当前账号、当前会话的未完成任务，再判断继续、纠正、切换或恢复。每个场景最多保留一个未完成事项，同一会话只有一个正在追问的问题。任务 24 小时后失效，工单进度可在同一用户的新会话查询。

明确的卡片选项、取消和提交由后端识别。开启 `AGENT_INTENT_ROUTING=true` 时，支持结构化输出的真实模型可补充意图、网点、自述时间、持伞状态、借还需求和拒绝意愿。识别请求只带本轮输入、当前任务类型和追问步骤。超时 8 秒、格式错误或置信度低于 0.75 会回退到规则。Fake Model 和关闭此开关的环境直接走规则。运营台 Trace 展示识别来源、任务动作、模型提取的字段名和回退原因。工具调用顺序、已核验事实与写入条件仍由工作流控制。

#### 本地验收

1. 进入 [归还核查 H5](http://127.0.0.1:5173/?demo_profile=demo-return-fee-user)，新建会话。发「我伞还了，设备怎么还在计费」，选择「伞已留在伞桩」。在追问网点时插问「附近哪里有可以还伞的网点？」，输入「科技园 A 口」。刷新后点击「继续归还核查」，应保留伞已留在桩内的信息。
2. 输入「半小时前在科技园 A 口还的」，再发「说错了，不是科技园 A 口，是科技园西门，时间改成18:10」。检查卡片里的订单号、西门和 18:10。点「稍后处理」，发送「确认提交归还核查」应被拒绝。点「继续归还核查」后重新核对，再点「提交核查」。
3. 在 [运营台工单中心](http://127.0.0.1:5174/tickets) 用管理员令牌登录，按工单号搜索，点「查看建单 Trace」。返回工单中心，填写处理人，选「待补充」，填写对客回复和内部备注。H5 发「我的工单到哪一步了？」仅看到对客信息。发送「补充说明：伞柄编号 UMB123」，运营台刷新后应显示补充记录。
4. 在该演示工单点「模拟设备补报」，再查工单。设备 18:00 确认归还，平台 18:21 收到记录，订单仍未关闭。再点「模拟关单与扣款」，查到 18:22 关单、实扣 ¥3.00，其中归还后计费 ¥1.00。以上是 `seed.json` 为西门订单 `US202611160301` 准备的独立测试事件，与客户自述时间分开。只有当前演示身份的这张订单发生变化，生产模式不挂载模拟接口。设备维修、关单和工单处理各自独立。
5. 运营台将工单更新为「已处理」并填写对客结论。H5 点击「查看工单进度」，选择「仍未解决」会回到核查中。运营再次处理后，选择「问题已解决」记录最终反馈。可在同一浏览器另开会话查进度。完整重演请使用新的无痕浏览器会话，避免复用已结单的演示身份。

也可用新演示身份一次发「一刻钟前在科技园西门把伞搁在桶里，人已经走了，表怎么还在走？」。线索完整时应直接展示确认卡，未确认前不会创建工单。回归用例见 `services/api/tests/test_dialogue.py` 和 `services/mock-business/tests/test_tickets.py`。

#### 未取伞计费与扣款异议

| 演示身份 | 测试动作 | 预期表现 |
| --- | --- | --- |
| [默认用户](http://127.0.0.1:5173/?demo_profile=demo-user) | 新建会话，发送「伞没弹出来，钱却在扣」，或分两次发送「伞没弹出来」「钱怎么还在扣」 | 核对当前租借、本人订单、开锁与取伞结果、账单。提示有开锁记录，尚不能确认取伞。没有报修、引导再借或将账单当成实扣 |
| 默认用户 | 选择「是这笔，没拿到伞」，点击「提交核查」 | 确认前不建单。提交时复查原订单，生成费用核查工单并允许查询进度。选择「不是这笔」可重新选择本人订单 |
| [重复扣款用户](http://127.0.0.1:5173/?demo_profile=demo-duplicate-payment-user) | 输入「这笔订单怎么显示扣了两次？」后追问「我确定两笔都扣了，帮我复核」 | 重新读取原订单的账单和支付流水，区分 ¥3.00 入账与撤销的预授权，展示扣款复核确认卡 |
| 重复扣款用户 | 点「稍后处理」，刷新后点「继续扣款复核」，再点「提交扣款复核」 | 仍关联 `DEMO-PAY-001`，可在运营台查看工单。若流水发生变化，需要重新确认 |

扣款复核使用同一订单的最新支付状态。两笔实扣、预授权中、预授权已撤销、支付处理中、已退款分别处理。运行 `services/api/tests/test_charge_review.py` 可复现用户确认前流水变化、订单不匹配和重复确认等情况。模型没有扣款、退款或停计费权限。

### 设备报修与停用

扫码失败时先区分在途订单、账户或支付限制和库存不足。符合设备故障条件并确认网点后，客服向用户致歉并登记疑似故障。运营台「设备维修」会出现待检修记录，开锁结果和报修编号保留在 Trace。相同网点 24 小时内收到 3 位不同用户反馈后，设备会暂停使用，从可借和可还推荐中移除。重复反馈按用户去重。运营人员完成检修后，可在运营台点「标记已维修」解除停用。维修记录保存在 mock-business 的 SQLite 数据库，Compose 使用持久卷。完整回复评测以试运行方式调用报修工具，避免改变运营维修队列。

本地验收可使用三个独立浏览器会话，切换到「扫码借伞失败」演示身份，在 H5 确认同一网点故障。第 1 次确认应显示「疑似故障 · 待检修」，第 3 位用户确认应显示「暂时停用 · 待维修」。在运营台核对去重人数，标记已维修后用「附近网点」验证设备重新进入可用范围。

扫码和订单澄清共用确认卡。切换「扫码借伞失败」场景后发送「我这边有一个桶扫码失败了」，先出现「确认网点」。点「是，这个网点」才核对开锁记录和替代网点，点「换个网点」可输入网点名、地标或桶身编号。默认身份也会对从上一句推测出的网点先确认。另开会话发送「我的费用有问题」，可点选订单，也可回复订单号或借伞时间。运营台将这类追问显示为「待补充信息」。

在 API 服务目录执行完整回复回归。保存批次时，`APP_DATABASE_PATH` 与本地运营台保持一致。

```bash
uv run python -m app.evals --full-reply --cases evals/investigation_cases.json --save

# 仅真实调用一条完整核查用例
uv run python -m app.evals --full-reply --live-model --env-file ../../.env \
  --cases evals/investigation_cases.json --case return-overcharge --save
```

### H5 模型测试

启动本地 API 和 Vite H5 后，访问 [模型测试](http://127.0.0.1:5173/model-test)，或点 H5 顶部的「模型测试」。用 `APP_ADMIN_TOKEN` 解锁后输入提示词，可以查看流式回复、首段文本耗时、总耗时和 Token。供应商错误会直接显示，测试轮次不会进入客服历史和运营统计。页面入口只在 Vite 开发模式出现，模型 Key 始终由后端读取。

测试页默认使用同一个模型。若要保持客服为 Fake Model，并单独测试配置的 OpenAI-Compatible 模型，设置 `MODEL_PROVIDER=fake` 和 `MODEL_TEST_PROVIDER=openai`。API 仍从 `.env` 读取已配置的 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 和 `OPENAI_MODEL`。

## 验证

```bash
cd services/api
uv run pytest

cd ../mock-business
uv run pytest

cd ../../apps/web
npm run typecheck
npm run build
```

## 当前边界

- 默认使用 Fake Model，配置 `MODEL_PROVIDER=openai` 后才会调用真实的 OpenAI-compatible 模型。
- Model Gateway 已统一文本增量、Tool Call 增量、Usage、完成事件、结构化输出、超时重试和失败记录。
- LangGraph Agent 已覆盖还伞失败、计费争议、附近网点和未知意图安全降级。
- Tool Executor 使用严格参数 Schema、用户身份注入、白名单、调用上限和 `tool_calls` 审计记录。
- 完整聊天记录保存在 `messages` 表；会话摘要保存在 `conversation_memories`，跨会话偏好保存在 `user_memories`。
- 模型上下文由安全规则、滚动摘要、白名单长期偏好、近期消息和本轮已核验业务结果组成。
- “还是不行”“那怎么办”等省略主语的追问会参考近期用户消息继承场景；无关新问题不会被旧场景带偏。
- 意图识别支持模型辅助和规则回退。用户偏好按明确表达提取，未完成任务另存于 `conversation_tasks`。
- `turn_traces` 记录每轮汇总，详情通过 `request_id` 关联 `tool_calls` 和 `model_calls`，不重复保存业务结果正文。
- 固定评测集可直接调用真实 Agent Graph 与模拟业务 API，默认不依赖外部模型和 API Key。
- Docker Compose 只公开 Nginx 入口，API 与模拟业务服务不直接暴露到公网；SQLite 使用命名卷持久化。
- 正式入口使用短时 HMAC 签名 Token 兑换 HttpOnly 会话；生产模式强制启用鉴权与 Secure Cookie。
- 演示入口为每个浏览器签发独立用户会话，模拟业务服务只允许受控的演示档案别名。
- 业务订单、计费、租借、网点和工单由独立 `mock-business` API 提供。
- SQLite 用于本地演示；Repository 边界可在后续替换为 PostgreSQL。
- 首期未实现 RAG 和人工客服接管。
- `X-Demo-User` 只为后端单元测试和显式关闭鉴权的本地调试保留；Compose 默认启用 `APP_AUTH_REQUIRED=true`，该请求头完全失效。
- `.env`、简历、PDF、运行时数据库和日志不会提交到仓库。
