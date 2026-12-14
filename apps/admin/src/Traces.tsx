import { ArrowLeft, ChevronLeft, ChevronRight, RefreshCw, Search } from "lucide-react"
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom"
import { useAdminData, type TraceDetail, type TracePage } from "./api"
import { Card, Empty, PanelHeading, PeriodSelect, RequestStatus, Status, Table,
  dateTime, decisionName, duration, integer, scenarioName, scenarios, statuses } from "./components"
import { selectedDays } from "./Overview"

const traceStatuses = ["started", "completed", "failed", "cancelled"]

export function TracesPage({ token }: { token: string }) {
  const [search, setSearch] = useSearchParams()
  const days = selectedDays(search.get("days"))
  const requestedPage = Number(search.get("page"))
  const page = Number.isInteger(requestedPage) && requestedPage > 0 && requestedPage <= 100_000 ? requestedPage : 1
  const status = search.get("status") ?? ""
  const scenario = search.get("scenario") ?? ""
  const fallback = search.get("safe_fallback") ?? ""
  const traceId = search.get("trace_id") ?? ""
  const params = new URLSearchParams({ days: String(days), page: String(page) })
  if (traceStatuses.includes(status)) params.set("status", status)
  if (scenario) params.set("scenario", scenario)
  if (fallback === "true" || fallback === "false") params.set("safe_fallback", fallback)
  if (traceId) params.set("trace_id", traceId)
  const state = useAdminData<TracePage>(`/traces?${params}`, token)
  const data = state.data
  const totalPages = data ? Math.max(1, Math.ceil(data.total / data.limit)) : 1
  function update(key: string, value: string) {
    const next = new URLSearchParams(search)
    if (value) next.set(key, value)
    else next.delete(key)
    if (key !== "page") next.delete("page")
    setSearch(next)
  }
  return <>
    <div className="page-heading">
      <div><h1>调用链 Trace</h1><p>每条记录对应一轮客服对话。点击 Trace ID 查看实际执行过程。</p></div>
      <button className="control" disabled={state.loading} onClick={state.reload}><RefreshCw size={15} />刷新</button>
    </div>
    <Card>
      <div className="filter-bar">
        <PeriodSelect days={days} onChange={(next) => update("days", String(next))} />
        <label className="filter"><span>场景</span><select className="control" value={scenario} onChange={(event) => update("scenario", event.target.value)}>
          <option value="">全部场景</option>
          {scenario && !Object.hasOwn(scenarios, scenario) && <option value={scenario}>{scenario}</option>}
          {Object.entries(scenarios).map(([key, label]) => <option value={key} key={key}>{label}</option>)}
        </select></label>
        <label className="filter"><span>状态</span><select className="control" value={status} onChange={(event) => update("status", event.target.value)}>
          <option value="">全部状态</option>
          {traceStatuses.map((key) => <option value={key} key={key}>{statuses[key].label}</option>)}
        </select></label>
        <label className="filter"><span>安全降级</span><select className="control" value={fallback} onChange={(event) => update("safe_fallback", event.target.value)}>
          <option value="">全部</option><option value="true">已降级</option><option value="false">未降级</option>
        </select></label>
        <form className="filter trace-search" key={traceId} onSubmit={(event) => {
          event.preventDefault()
          update("trace_id", String(new FormData(event.currentTarget).get("traceId") ?? "").trim())
        }}>
          <label htmlFor="trace-search">Trace ID</label>
          <div className="search-row">
            <input className="control" id="trace-search" name="traceId" placeholder="输入 Trace ID 或前缀" defaultValue={traceId} maxLength={80} />
            <button className="control" type="submit" aria-label="搜索 Trace"><Search size={16} /></button>
          </div>
        </form>
        <button className="control quiet" onClick={() => setSearch({})}>重置</button>
      </div>
      <RequestStatus {...state} retry={state.reload} />
      {data && <>
        {data.items.length ? <Table>
          <thead><tr>{["Trace ID", "咨询场景", "状态", "安全降级", "总耗时", "Token", "开始时间"].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{data.items.map((trace) => <tr key={trace.id}>
            <td><Link className="text-link mono" to={`/traces/${encodeURIComponent(trace.id)}${search.size ? `?${search}` : ""}`}
              title={trace.id}>{trace.id.slice(0, 12)}</Link></td>
            <td>{scenarioName(trace.scenario)}</td>
            <td><Status value={trace.status} /></td>
            <td>{trace.safe_fallback ? <span className="pill amber">已降级</span> : "—"}</td>
            <td>{duration(trace.duration_ms)}</td><td>{integer(trace.total_tokens)}</td><td>{dateTime(trace.created_at)}</td>
          </tr>)}</tbody>
        </Table> : <Empty>当前筛选条件下暂无记录。</Empty>}
        <div className="pagination">
          <span>共 {integer(data.total)} 条 · 第 {page} / {totalPages} 页</span>
          <div className="actions">
            <button className="control" aria-label="上一页" disabled={page <= 1} onClick={() => update("page", String(Math.min(page - 1, totalPages)))}><ChevronLeft size={16} /></button>
            <button className="control" aria-label="下一页" disabled={page >= totalPages} onClick={() => update("page", String(page + 1))}><ChevronRight size={16} /></button>
          </div>
        </div>
      </>}
    </Card>
  </>
}

const routeNames = { rule: "规则识别", model: "模型辅助识别", fallback: "回退到规则" }
const actionNames: Record<string, string> = {
  refine: "补充后重新识别",
  start: "开始处理", switch: "切换问题", pause: "暂停", resume: "恢复", correct: "更正线索",
  continue: "继续处理", cancel: "取消", retry: "等待重试",
}
const fieldNames: Record<string, string> = {
  station: "网点", reported_time: "自述时间", physical: "雨伞去向", purpose: "借还需求", decline: "拒绝申请",
}

export function TraceDetailPage({ token }: { token: string }) {
  const { traceId } = useParams()
  const { search } = useLocation()
  const state = useAdminData<TraceDetail>(`/traces/${encodeURIComponent(traceId ?? "")}`, token)
  const detail = state.data
  const trace = detail?.trace
  return <>
    <Link className="back-link" to={`/traces${search}`}><ArrowLeft size={16} />返回调用链</Link>
    <div className="page-heading">
      <div><h1>调用链详情</h1><p className="mono">{traceId}</p></div>
      <button className="control" disabled={state.loading} onClick={state.reload}><RefreshCw size={15} />刷新</button>
    </div>
    <RequestStatus {...state} retry={state.reload} />
    {trace && detail && <>
      <Card className="detail-summary">
        <div><span>咨询场景</span><strong>{scenarioName(trace.scenario)}</strong></div>
        <div><span>轮次状态</span><Status value={trace.status} /></div>
        <div><span>总耗时</span><strong>{duration(trace.duration_ms)}</strong></div>
        <div><span>输入 / 输出 Token</span><strong>{integer(trace.prompt_tokens)} / {integer(trace.completion_tokens)}</strong></div>
        <div><span>开始时间</span><strong>{dateTime(trace.created_at)}</strong></div>
      </Card>
      {detail.routing && <Card className="mb-3.5">
        <PanelHeading title="意图识别与任务切换" />
        <dl className="data-pairs">
          <div><dt>识别方式</dt><dd>{routeNames[detail.routing.source]}</dd></div>
          <div><dt>任务动作</dt><dd>{actionNames[detail.routing.action] ?? detail.routing.action}</dd></div>
          <div><dt>模型提取字段</dt><dd>{detail.routing.slots.map(field => fieldNames[field] ?? field).join("、") || "—"}</dd></div>
          {detail.routing.fallback_code && <div><dt>回退原因</dt><dd className="mono wrap">{detail.routing.fallback_code}</dd></div>}
        </dl>
      </Card>}
      {detail.decision && <Card className="mb-3.5">
        <PanelHeading title="客服决策" />
        <dl className="data-pairs">
          <div><dt>结果</dt><dd>{decisionName(detail.decision.outcome)}</dd></div>
          <div><dt>判断依据</dt><dd className="wrap">{detail.decision.reason}</dd></div>
          <div><dt>模型规划轮数</dt><dd>{integer(detail.decision.planning_rounds)}</dd></div>
        </dl>
      </Card>}
      <Card>
        <PanelHeading title="执行时间轴" detail="相对轮次起点 · 工具和模型调用" />
        <Timeline detail={detail} />
      </Card>
      <div className="details-grid">
        <Card><PanelHeading title="模型上下文" />
          <dl className="data-pairs">
            <div><dt>用户输入字符</dt><dd>{trace.input_chars}</dd></div>
            <div><dt>近期消息</dt><dd>{trace.recent_message_count} 条</dd></div>
            <div><dt>滚动摘要</dt><dd>{trace.summary_used ? "已使用" : "未使用"}</dd></div>
            <div><dt>长期记忆</dt><dd>{trace.long_term_memory_count} 项</dd></div>
          </dl>
        </Card>
        <Card><PanelHeading title="状态与标记" />
          <dl className="data-pairs">
            <div><dt>安全降级</dt><dd>{trace.safe_fallback ? <span className="pill amber">已触发</span> : "未触发"}</dd></div>
            <div><dt>轮次错误码</dt><dd className="mono">{trace.error_code ?? "—"}</dd></div>
            <div><dt>工具 / 模型调用</dt><dd>{trace.tool_call_count} / {trace.model_call_count}</dd></div>
            <div><dt>请求 ID</dt><dd className="mono wrap">{trace.request_id}</dd></div>
          </dl>
        </Card>
      </div>
    </>}
  </>
}

function Timeline({ detail }: { detail: TraceDetail }) {
  const planningRounds = detail.decision?.planning_rounds ?? 0
  const classifier = detail.routing && detail.routing.source !== "rule" ? 1 : 0
  const spans = [
    ...detail.tool_spans.map((span) => ({
      ...span, kind: "tool", type: "工具", label: span.name, meta: span.retryable ? "可重试" : null,
    })),
    ...detail.model_spans.map((span, index) => ({
      ...span, kind: "model", type: index < classifier ? "意图识别"
        : index - classifier < planningRounds ? `模型规划 ${index + 1 - classifier}` : "模型",
      label: `${span.provider} / ${span.model}`, meta: `${integer(span.total_tokens)} token`, reason: null,
    })),
  ].sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
  if (!spans.length) return <Empty>该轮没有已记录的工具或模型调用。</Empty>
  const start = Date.parse(detail.trace.created_at)
  const offset = (at: string) => Math.max(0, Date.parse(at) - start)
  const end = Math.max(detail.trace.duration_ms ?? 0, ...spans.map((span) => offset(span.completed_at ?? span.created_at)))
  const scale = Math.max(1, end)
  return <div className="timeline">
    <div className="timeline-axis" aria-hidden="true">
      <span>调用步骤</span><div><span>0 ms</span><span>{duration(Math.round(end / 2))}</span><span>{duration(end)}</span></div><span>状态 / 耗时</span>
    </div>
    {spans.map((span) => {
      const left = offset(span.created_at) / scale * 100
      const width = span.completed_at ? Math.max(0, offset(span.completed_at) - offset(span.created_at)) / scale * 100 : 0
      return <div className="timeline-row" key={`${span.kind}-${span.id}`}>
        <div>
          <small>{span.type}</small><strong className="mono wrap">{span.label}</strong>
          {span.reason && <small className="wrap">{span.reason}</small>}
        </div>
        <div className="span-track" aria-label={`开始于 ${duration(offset(span.created_at))}`}>
          <i className={span.kind === "model" ? "model-span" : ""} style={{ left: `${left}%`, width: `${width}%` }} />
        </div>
        <div className="span-info"><Status value={span.status} /><span>{duration(span.latency_ms)}</span>
          {(span.error_code || span.meta) && <small className="wrap">{[span.error_code, span.meta].filter(Boolean).join(" · ")}</small>}
        </div>
      </div>
    })}
  </div>
}
