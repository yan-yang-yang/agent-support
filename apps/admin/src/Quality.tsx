import { ArrowLeft, RefreshCw } from "lucide-react"
import { Fragment, useState } from "react"
import { Link, useParams } from "react-router-dom"
import { useAdminData, type EvalDetail, type EvalRun } from "./api"
import { Card, Empty, PanelHeading, RequestStatus, Status, Table, dateTime, decisionName, duration, integer, percent, scenarioName } from "./components"

const stageLabels = {
  agent: "Agent 路由与工具",
  model: "模型调用",
  reply: "最终回复",
  pipeline: "客服链路",
}

function modeLabel(run: EvalRun) {
  if (run.mode !== "full_reply") return "Agent 规则"
  if (run.model_provider === "fake") return "完整客服回复 · 模拟模型"
  if (run.model_provider === "openai-compatible") return "完整客服回复 · 真实模型"
  return "完整客服回复"
}

export function QualityPage({ token }: { token: string }) {
  const state = useAdminData<EvalRun[]>("/eval-runs", token)
  return <>
    <div className="page-heading">
      <div><h1>客服质量</h1><p>查看公共雨伞客服的离线回归评测与失败用例。</p></div>
      <button className="control" disabled={state.loading} onClick={state.reload}><RefreshCw size={15} />刷新</button>
    </div>
    <Card>
      <PanelHeading title="历史评测批次" detail="最近 30 次保存的评测" />
      <RequestStatus {...state} retry={state.reload} />
      {state.data && (state.data.length ? <Table>
        <thead><tr>{["批次 ID", "用例集", "评测范围", "运行时间", "用例数", "通过", "失败", "通过率"].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{state.data.map((run) => <tr key={run.id}>
          <td><Link to={`/quality/${encodeURIComponent(run.id)}`} className="text-link mono" title={run.id}>{run.id.slice(0, 12)}</Link></td>
          <td className="mono">{run.suite}</td>
          <td>{modeLabel(run)}{run.model && <div className="mono">{run.model}</div>}</td>
          <td>{dateTime(run.created_at)}</td>
          <td>{integer(run.total)}</td><td>{integer(run.passed)}</td><td>{integer(run.total - run.passed)}</td>
          <td>{percent(run.pass_rate)}</td>
        </tr>)}</tbody>
      </Table> : <Empty>暂无评测记录。在 API 服务目录运行 <code>uv run python -m app.evals --save</code> 后刷新。</Empty>)}
    </Card>
  </>
}

export function QualityDetailPage({ token }: { token: string }) {
  const { runId } = useParams()
  const [onlyFailed, setOnlyFailed] = useState(false)
  const [expandedCase, setExpandedCase] = useState<string | null>(null)
  const state = useAdminData<EvalDetail>(`/eval-runs/${encodeURIComponent(runId ?? "")}`, token)
  const run = state.data
  const results = run?.results.filter((result) => !onlyFailed || !result.passed)
  return <>
    <Link to="/quality" className="back-link"><ArrowLeft size={16} />返回评测批次</Link>
    <div className="page-heading"><div><h1>评测批次详情</h1><p className="mono">{runId}</p></div></div>
    <RequestStatus {...state} retry={state.reload} />
    {run && <>
      <Card className="detail-summary">
        <div><span>{modeLabel(run)}</span><strong className="mono">{run.model ?? run.suite}</strong></div>
        <div><span>通过率</span><strong>{percent(run.pass_rate)}</strong></div>
        <div><span>通过 / 总数</span><strong>{run.passed} / {run.total}</strong></div>
        <div><span>失败</span><strong>{run.total - run.passed}</strong></div>
        <div><span>运行时间</span><strong>{dateTime(run.created_at)}</strong></div>
      </Card>
      <Card>
        <PanelHeading title="用例结果" action={<label className="checkbox-label">
          <input type="checkbox" checked={onlyFailed} onChange={(event) => setOnlyFailed(event.target.checked)} />只看失败
        </label>} />
        {results?.length ? <Table className="quality-table">
          <thead><tr>{["用例", "预期行为", "实际行为", "判定", "差异"].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
          <tbody>{results.map((result) => <Fragment key={result.case_id}><tr>
            <td><strong>{result.description ?? result.case_id}</strong><small className="mono">{result.case_id}</small></td>
            <td>{result.expected_scenario ? scenarioName(result.expected_scenario) : "—"}
              {result.required_tools.length > 0 && <small>必需：{result.required_tools.join("、")}</small>}
              {result.forbidden_tools.length > 0 && <small>禁用：{result.forbidden_tools.join("、")}</small>}
              {result.expected_safe_fallback !== null && <small>降级：{result.expected_safe_fallback ? "是" : "否"}</small>}
            </td>
            <td>{scenarioName(result.actual_scenario)}<small>{result.executed_tools.join("、") || "无工具调用"}</small>
              {result.actual_safe_fallback !== null && <small>降级：{result.actual_safe_fallback ? "是" : "否"}</small>}
              {result.reply && <button type="button" className="text-link mt-1"
                aria-expanded={expandedCase === result.case_id}
                onClick={() => setExpandedCase(expandedCase === result.case_id ? null : result.case_id)}>
                {expandedCase === result.case_id ? "收起答复与 Trace" : "查看答复与 Trace"}
              </button>}
            </td>
            <td><span className={`pill ${result.passed ? "green" : "red"}`}>{result.passed ? "通过" : "失败"}</span></td>
            <td>{result.issues?.length ? <ul className="differences">{result.issues.map((issue, index) => (
              <li key={`${issue.code}-${index}`}><strong>{stageLabels[issue.stage]}</strong> · {issue.message}</li>
            ))}</ul> : result.failures.length ? <ul className="differences">{result.failures.map((failure, index) => <li key={`${index}-${failure}`}>{failure}</li>)}</ul> : "—"}</td>
          </tr>
          {result.reply && expandedCase === result.case_id && <tr>
            <td colSpan={5}><ReplyEvidence reply={result.reply} /></td>
          </tr>}</Fragment>)}</tbody>
        </Table> : <Empty>{onlyFailed ? "该批次没有失败用例。" : "该批次没有用例。"}</Empty>}
      </Card>
    </>}
  </>
}

function ReplyEvidence({ reply }: { reply: NonNullable<EvalDetail["results"][number]["reply"]> }) {
  const detail = reply.trace
  return <section className="details-grid mb-3">
    <div>
      <h3 className="font-semibold">最终客服回复</h3>
      <p className="mt-2 whitespace-pre-wrap">{reply.content || "未产生最终回复。"}</p>
      {reply.fallback_reason && <p className="mt-2 text-amber-800">模型兜底 · {reply.fallback_reason}</p>}
    </div>
    <div>
      <h3 className="font-semibold">评测 Trace 快照</h3>
      {detail ? <>
        <p className="mono mt-2 wrap">{detail.trace.id}</p>
        <p className="mt-1"><Status value={detail.trace.status} /> · {duration(detail.trace.duration_ms)}</p>
        {detail.decision && <div className="mt-2">
          <p>{decisionName(detail.decision.outcome)} · 模型规划 {integer(detail.decision.planning_rounds)} 轮</p>
          <p className="mt-1 wrap">{detail.decision.reason}</p>
        </div>}
        <ul className="mt-2 space-y-1">
          {detail.tool_spans.map((span) => <li key={span.id}>
            {span.name} · <Status value={span.status} />
            {span.reason && <small className="wrap">{span.reason}</small>}
          </li>)}
          {detail.model_spans.map((span) => <li key={span.id}>
            {span.model} · <Status value={span.status} /> · {integer(span.total_tokens)} Token
          </li>)}
        </ul>
      </> : <p className="mt-2">该轮未生成 Trace。</p>}
    </div>
  </section>
}
