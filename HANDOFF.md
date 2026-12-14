# 公共雨伞智能客服开发交接

更新于 2026-12-14。代码基线为 `feat/admin-observability` 分支的 `e97ee59`，文档提交在其后。接手时先核对实际分支和工作区，保留后续改动。

## 新会话从这里开始

> 请先读仓库根目录的 HANDOFF.md 和 README.md，核对当前代码与交接基线的差异。接着开发第三阶段的受控动态工具规划，先用「未取伞却计费」做一个可回退的试点。复用现有专项调查里的只读工具选择机制，保留后端的身份校验、事实核验、写入确认和幂等控制。请直接实现、测试，并在完成时给出 H5 和运营台的手动验收步骤。暂不做 RAG、实时转人工或 Text2SQL。

如果打开的是父目录 `agent-demo`，先进入 `agent-support/`。以下命令均从 Git 仓库根目录执行。

```bash
git status --short --branch
git log -5 --oneline
git diff --stat e97ee59..HEAD
```

- 仓库为 [yan-yang-yang/agent-support](https://github.com/yan-yang-yang/agent-support)。本轮只做了本地提交，未推送或部署。换机器时先确认能读到这些提交。
- `e8a3981` 完成第一阶段业务核验与防误操作。 `bb7cceb` 加入模型辅助理解、多轮任务和工单处理。 `e97ee59` 补齐未取伞计费与重复扣款复核。
- 项目目标是能在简历和面试中完整演示的公共雨伞客服。客户从小程序跳到自研 H5，入口只传登录身份。订单、扫码位置、归还地点都需要结合用户表达与业务数据确定。
- 采用 React、TypeScript、Vite、shadcn/ui、FastAPI、SSE、LangGraph、SQLite 和可切换的 OpenAI-Compatible Model Gateway。业务数据来自独立的模拟服务。运营人员异步处理工单，实时坐席接管仍待开发。
- 仓库只放项目内容。不要提交简历、个人资料、`.env`、令牌、数据库、聊天记录或运行日志。不要把模型密钥传给前端或写进文档。

## 当前实现和代码入口

**普通业务由规则编排，部分口语输入由模型理解，专项演示已支持有限的动态工具选择。** 新阶段的重点是把已有能力安全地复用到普通业务。

| 路径 | 接手时重点看什么 |
| --- | --- |
| [H5 对话状态](apps/web/src/hooks/useSupportChat.ts) · [消息列表](apps/web/src/components/chat/MessageList.tsx) · [确认卡](apps/web/src/components/chat/ClarificationCard.tsx) | 流式消息、历史恢复、最新卡片的 `reply_to`、稍后处理与继续任务 |
| [API 入口](services/api/app/application.py) · [SSE](services/api/app/sse.py) | 认证和会话归属、保存用户消息、加载记忆、调用 `prepare` 与 `stream_turn`、核验回复、持久化助手消息和任务 |
| [对话调度](services/api/app/agent/dialogue.py) · [意图提取](services/api/app/agent/intent.py) · [规则路由](services/api/app/agent/router.py) | `prepare_turn` 生成 `TurnPlan`，处理插问、恢复、更正和取消。明确的操作由规则识别，模型只能给出受限意图与线索 |
| [AgentRunner](services/api/app/agent/runner.py) · [LangGraph](services/api/app/agent/graph.py) · [普通工具规划](services/api/app/agent/planner.py) | 先检查提交资格，再分派专项调查或普通图。普通图按分类、规划、执行、再规划、组装答复或降级运行 |
| [归还计费](services/api/app/agent/return_pending.py) · [取伞与扣款复核](services/api/app/agent/charge_review.py) · [普通复核](services/api/app/agent/reviews.py) | 区分用户自述、设备记录和实际支付。核对订单、确认卡和最新业务状态后才能提交 |
| [专项调查](services/api/app/agent/investigation.py) · [工具候选与依赖](services/api/app/agent/investigation_evidence.py) · [结论计算](services/api/app/agent/investigation_verdict.py) | `available_tools` 计算候选，`_plan` 选只读工具，`_batch` 并发读取。无效规划由规则补查。部分专项调用通过 `_call` 直接访问业务网关并记录 Trace |
| [工具执行器](services/api/app/tools/executor.py) · [参数与类型](services/api/app/tools/types.py) · [风险策略](services/api/app/tools/risk_policy.py) · [业务网关](services/api/app/business.py) | 普通业务的工具白名单、参数校验、服务端注入用户身份、工具预算、调用日志 |
| [会话任务](services/api/app/tasks.py) · [会话仓库](services/api/app/repository.py) · [记忆](services/api/app/memory/service.py) | 完整历史、滚动摘要、长期偏好和未完成任务分别管理 |
| [工单对话](services/api/app/agent/tickets.py) · [模拟工单库](services/mock-business/app/tickets.py) · [模拟数据](services/mock-business/app/seed.json) | 按登录用户查单，按版本提交补充、确认解决或重新核查。设备补报与关单是两个独立的演示事件 |
| [管理 API](services/api/app/admin/routes.py) · [工单中心](apps/admin/src/Tickets.tsx) · [Trace](apps/admin/src/Traces.tsx) · [评测](apps/admin/src/Quality.tsx) | 运营处理、内部备注、调用时间轴、意图来源、任务动作与评测批次 |

### 容易混淆的边界

1. **模型有三种用途。** 意图提取、专项工具选择、回复生成分别触发。设置 `AGENT_INTENT_ROUTING=false` 只关闭意图提取。真实模型结构化识别超时 8 秒、置信度低于 0.75 或输出无效时回退规则。Fake Model 跳过语义识别。确认卡等部分答复直接使用核验文本，单轮零模型调用也可能正常。
2. **普通图和专项调查走两条路径。** `InvestigationRunner` 仅在非生产环境装配。三个专项场景仍按演示用户档案和问题匹配，每轮最多两次模型规划，每次最多选三个工具，总工具预算最多六次，写操作也占预算。普通图默认 `AGENT_MAX_TOOL_CALLS=6`。只修改 `planner.py` 不会覆盖所有演示。
3. **聊天历史不代表授权。** `conversation_tasks` 按用户、会话、场景隔离，同一会话仅一个等待回答的任务，可暂停多个不同场景。任务引用服务端卡片，24 小时后过期。恢复归还核查会重查订单与设备。新会话可按用户查工单，不能沿用旧会话的确认卡。
4. **业务数据有不同来源。** 订单计费金额与支付实扣、开锁成功与实际取伞、客户自述时间与设备确认时间分别核验。客服界面给出简短的澄清卡、歉意和下一步。证据缺口、工具错误和内部备注留在运营侧。
5. **写操作各有条件。** 建单需要明确确认。取伞和扣款复核会比对最新记录与确认快照。工单更新需要匹配版本。确认故障网点并排除订单、账户、库存等限制后才可登记疑似故障。24 小时内 3 位独立用户报告可触发模拟停用。维修、工单处理、关单和退款彼此独立。

## 本地启动和验收

先看现有服务是否存活，避免重复占用端口。交接时开发环境使用真实模型 `gpt-6-sol`，模拟业务独立运行。临时会话数据库和管理员令牌可能来自启动时的环境变量。重启前核对 `APP_DATABASE_PATH` 和 `APP_ADMIN_TOKEN` 的来源，勿打印密钥。切换数据库会导致运营台看不到先前的 Trace。

```bash
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8010/health
```

新环境仅在缺少 `.env` 时从 `.env.example` 复制。演示可先用 `MODEL_PROVIDER=fake`。运营台需设置独立的 `APP_ADMIN_TOKEN`，可用 `openssl rand -hex 32` 生成。启用真实模型时在后端设置 `MODEL_PROVIDER=openai`、`OPENAI_BASE_URL`、`OPENAI_MODEL`、`OPENAI_API_KEY`，真实调用会产生用量。

**方式一，Docker Compose。** 执行 `docker compose --profile admin up -d --build`。默认入口为 [H5](http://127.0.0.1/) 和 [运营台](http://127.0.0.1:8081/)。本轮本机没有 Docker CLI，验收使用下方分进程方式。

**方式二，分进程开发。** Python 3.12+、uv、Node.js 与 npm。首次启动在两个 Python 服务目录分别执行 `uv sync`，在两个前端目录分别执行 `npm ci`。确保根目录 `.env` 中的 `MOCK_BUSINESS_INTERNAL_TOKEN` 与 `APP_BUSINESS_INTERNAL_TOKEN` 一致。以下四条分别在仓库根目录的独立终端执行。

```bash
cd services/mock-business && MOCK_BUSINESS_DATABASE_PATH=data/maintenance.sqlite3 uv run uvicorn app.main:app --host 127.0.0.1 --port 8010 --env-file ../../.env
cd services/api && uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --env-file ../../.env
cd apps/web && npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
cd apps/admin && npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

### 手动测试

访问 [H5](http://127.0.0.1:5173/)、[工单中心](http://127.0.0.1:5174/tickets)、[调用链](http://127.0.0.1:5174/traces)。每组新建会话。演示身份与浏览器客户端绑定，模拟关单后要从初始数据完整重演，使用新的浏览器上下文。

| 演示入口 | 动作 | 验收点 |
| --- | --- | --- |
| [归还核查](http://127.0.0.1:5173/?demo_profile=demo-return-fee-user) | 发「我伞还了，设备怎么还在计费」，选「伞已留在伞桩」，插问「附近哪里能还伞」，输入「科技园 A 口」。刷新后继续归还核查，发「半小时前在科技园 A 口还的」，再发「说错了，是科技园西门，时间改成18:10」 | 已提供的线索不重复追问。确认卡显示更正后的地点和自述时间。暂停后直接输入确认文案不能建单 |
| 同一归还核查工单 | 恢复并提交。运营台设为待补充，分别填写对客回复和内部备注。H5 发「我的工单到哪一步了」「补充说明：伞柄编号 UMB123」。运营台模拟补报，再模拟关单 | H5 看不到内部备注。西门订单 `US202611160301` 的设备确认、平台收到记录、关单时间依次为 18:00、18:21、18:22，实扣 ¥3.00，归还后计费 ¥1.00。处理后可选「仍未解决」或「问题已解决」 |
| 同一演示档案的新会话 | 发「订单已结束，为什么还伞后还有计费？」 | 命中单独的已结单样例 `DEMO-RETURN-001`，18:00 归还，18:20 关单，实扣 ¥4.00，待复核 ¥2.00。不要混用上一行数据 |
| [未取伞计费](http://127.0.0.1:5173/?demo_profile=demo-user) | 发「伞没弹出来，钱却在扣」，也可拆成两轮。选「是这笔，没拿到伞」，再提交核查 | 核对租借、本人订单、开锁与取伞、账单。先确认订单，不引导再次借伞，不登记故障，不自动退款 |
| [重复扣款](http://127.0.0.1:5173/?demo_profile=demo-duplicate-payment-user) | 发「这笔订单怎么显示扣了两次？」再发「我确定两笔都扣了，帮我复核」。暂停、刷新、继续扣款复核 | 沿用 `DEMO-PAY-001`，重新查询流水，区分 ¥3.00 实扣与撤销的预授权。流水改变应重新确认 |
| [扫码失败](http://127.0.0.1:5173/?demo_profile=demo-borrow-failure-user) | 发「我这边有一个桶扫码失败了」。另用默认用户发「科技园 A 口扫码失败，提示我有未结束的订单」 | 位置模糊时先确认网点。订单限制不计入设备故障人数 |

### 质量基线

在 `e97ee59` 上，API 118 项、模拟业务 50 项测试通过。两套 Fake Model 完整回复评测分别通过 6/6 和 5/5。两个 React 项目构建成功。另用浏览器联测 H5 与运营台，并用真实模型验证过「一刻钟前在科技园西门把伞搁在桶里，人已经走了，表怎么还在走？」可直接生成确认卡。真实模型验证仅覆盖部分场景。

```bash
(cd services/api && uv run python -m pytest --tb=short)
(cd services/mock-business && uv run python -m pytest --tb=short)
(cd apps/web && npm run build)
(cd apps/admin && npm run build)
(cd services/api && uv run python -m app.evals --full-reply --env-file ../../.env --business-base-url http://127.0.0.1:8010)
(cd services/api && uv run python -m app.evals --full-reply --env-file ../../.env --business-base-url http://127.0.0.1:8010 --cases evals/investigation_cases.json)
```

评测需启动模拟业务，优先使用隔离测试库。完整回复模式默认使用 Fake Model，显式加 `--live-model` 才调用供应商。加 `--save` 可将批次写到 `APP_DATABASE_PATH` 对应的运营台。仅跑默认 Agent 评测不会覆盖完整的 SSE、任务恢复和专项调查路径。

## 第三阶段建议，尚未实现

**首个可交付目标是让普通咨询也能根据已有证据选择下一步，同时能随时退回现有流程。** 建议先限制在 `pickup_charge`，保留当前规则基线，用同一批输入对照两种模式。

1. 先读 [取伞与复核测试](services/api/tests/test_charge_review.py)、[专项调查测试](services/api/tests/test_investigation.py)、[多轮任务测试](services/api/tests/test_dialogue.py) 和 [防误操作测试](services/api/tests/test_customer_safety.py)。梳理当前每一步所需事实、允许的只读工具、何时必须澄清。
2. 从专项调查中提取通用的只读候选选择和输出校验。为普通图增加单独的规划开关，默认沿用现有行为。模型只能在后端给出的候选里选择读取、澄清或结束。后端根据已核验对象填充参数，校验前置条件和必查项。
3. 未锁定本人订单时先澄清。锁定后可并行读取取伞与计费记录。缺少必查证据时拒绝提前结束。模型超时、越权、重复选工具或无进展时回退，计入已有工具预算。不要把完整 `TOOL_DEFINITIONS` 直接当成只读白名单，里面仍有建单工具。
4. 继续由后端处理确认卡、快照校验、幂等写入和对客事实。Trace 记录候选、实际选择、规则补查原因、耗时和用量，避免记录密钥或模型内部推理。将意图识别、工具规划和回复生成分开统计。
5. 补充测试覆盖模型拒答、超时、非法工具、选错订单、重复调用、证据变化、旧卡重放和预算耗尽。比较两种模式的正确率、工具次数、耗时和 Token。通过后再扩至归还核查和重复扣款，逐步解除专项场景与演示身份的绑定。

后续可继续完善跨会话工单追踪、多轮评测、按事项统计解决率，以及运营台只读 Text2SQL。每完成一个阶段，更新本文件中的基线、验证结果、尚未完成的工作，并向用户给出可以直接操作的测试步骤。
