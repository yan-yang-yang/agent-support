import { ArrowLeft, RefreshCw } from "lucide-react"
import { useState } from "react"
import { Link, useParams } from "react-router-dom"
import { useAdminData, type EvalDetail, type EvalRun } from "./api"
import { Card, Empty, PanelHeading, RequestStatus, Table, dateTime, integer, percent, scenarioName } from "./components"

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
        <thead><tr>{["批次 ID", "用例集", "运行时间", "用例数", "通过", "失败", "通过率"].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{state.data.map((run) => <tr key={run.id}>
          <td><Link to={`/quality/${encodeURIComponent(run.id)}`} className="text-link mono" title={run.id}>{run.id.slice(0, 12)}</Link></td>
          <td className="mono">{run.suite}</td><td>{dateTime(run.created_at)}</td>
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
  const state = useAdminData<EvalDetail>(`/eval-runs/${encodeURIComponent(runId ?? "")}`, token)
  const run = state.data
  const results = run?.results.filter((result) => !onlyFailed || !result.passed)
  return <>
    <Link to="/quality" className="back-link"><ArrowLeft size={16} />返回评测批次</Link>
    <div className="page-heading"><div><h1>评测批次详情</h1><p className="mono">{runId}</p></div></div>
    <RequestStatus {...state} retry={state.reload} />
    {run && <>
      <Card className="detail-summary">
        <div><span>用例集</span><strong className="mono">{run.suite}</strong></div>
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
          <tbody>{results.map((result) => <tr key={result.case_id}>
            <td><strong>{result.description ?? result.case_id}</strong><small className="mono">{result.case_id}</small></td>
            <td>{result.expected_scenario ? scenarioName(result.expected_scenario) : "—"}
              {result.required_tools.length > 0 && <small>必需：{result.required_tools.join("、")}</small>}
              {result.forbidden_tools.length > 0 && <small>禁用：{result.forbidden_tools.join("、")}</small>}
              {result.expected_safe_fallback !== null && <small>降级：{result.expected_safe_fallback ? "是" : "否"}</small>}
            </td>
            <td>{scenarioName(result.actual_scenario)}<small>{result.executed_tools.join("、") || "无工具调用"}</small>
              {result.actual_safe_fallback !== null && <small>降级：{result.actual_safe_fallback ? "是" : "否"}</small>}
            </td>
            <td><span className={`pill ${result.passed ? "green" : "red"}`}>{result.passed ? "通过" : "失败"}</span></td>
            <td>{result.failures.length ? <ul className="differences">{result.failures.map((failure, index) => <li key={`${index}-${failure}`}>{failure}</li>)}</ul> : "—"}</td>
          </tr>)}</tbody>
        </Table> : <Empty>{onlyFailed ? "该批次没有失败用例。" : "该批次没有用例。"}</Empty>}
      </Card>
    </>}
  </>
}
