import { ArrowRight, RefreshCw } from "lucide-react"
import { Link, useSearchParams } from "react-router-dom"
import { useAdminData, type Overview } from "./api"
import { Card, Empty, PanelHeading, PeriodSelect, RequestStatus, duration, integer, percent, scenarioName } from "./components"

export function selectedDays(value: string | null) {
  const days = Number(value)
  return [1, 7, 30].includes(days) ? days : 7
}

export function OverviewPage({ token }: { token: string }) {
  const [search, setSearch] = useSearchParams()
  const days = selectedDays(search.get("days"))
  const state = useAdminData<Overview>(`/overview?days=${days}`, token)
  const data = state.data
  const metrics = data ? [
    { label: "对话轮次", value: integer(data.total_turns), note: "包含处理中与已取消", link: `/traces?days=${days}` },
    { label: "轮次失败率", value: percent(data.failure_rate), note: `${data.failed_turns} 轮失败`, link: `/traces?days=${days}&status=failed` },
    { label: "安全降级率", value: percent(data.safe_fallback_rate), note: `${data.safe_fallback_turns} 轮降级`, link: `/traces?days=${days}&safe_fallback=true` },
    { label: "P95 耗时", value: duration(data.p95_duration_ms), note: "已结束且已记录耗时的轮次" },
    { label: "累计 Token", value: integer(data.total_tokens), note: "各轮模型用量，含模拟估算" },
  ] : []
  return <>
    <div className="page-heading">
      <div><h1>客服概览</h1><p>查看公共雨伞智能客服的运行统计与异常轮次。</p></div>
      <div className="actions">
        <PeriodSelect days={days} onChange={(next) => setSearch({ days: String(next) })} />
        <button className="control" onClick={state.reload} disabled={state.loading}><RefreshCw size={15} />刷新</button>
      </div>
    </div>
    <RequestStatus {...state} retry={state.reload} />
    {data && <>
      <div className="metrics">
        {metrics.map((metric) => <Card className="metric" key={metric.label}>
          <h2>{metric.label}</h2><strong>{metric.value}</strong><p>{metric.note}</p>
          {metric.link && <Link className="metric-link" to={metric.link} aria-label={`查看${metric.label}对应的 Trace`}><ArrowRight size={16} /></Link>}
        </Card>)}
      </div>
      <div className="overview-grid">
        <Card>
          <PanelHeading title="对话趋势" detail="北京时间 · 按日统计" />
          {data.total_turns ? <Trend data={data} /> : <Empty>该时间范围暂无对话。可在 H5 发起一轮咨询后刷新。</Empty>}
        </Card>
        <Card>
          <PanelHeading title="咨询场景" detail="点击场景查看对应调用链" />
          {data.scenarios.length ? <div className="scenario-list">
            {data.scenarios.map(({ scenario, total_turns }) => {
              const share = total_turns / data.total_turns
              return <Link to={`/traces?days=${days}&scenario=${encodeURIComponent(scenario)}`} className="scenario-row" key={scenario}>
                <span>{scenarioName(scenario)}</span><strong>{integer(total_turns)} <small>{percent(share)}</small></strong>
                <span className="scenario-meter"><i style={{ width: `${100 * share}%` }} /></span>
              </Link>
            })}
          </div> : <Empty>暂无场景数据。</Empty>}
        </Card>
      </div>
      <p className="metric-note">失败率和降级率以已结束轮次为分母，其中包含已取消轮次。</p>
    </>}
  </>
}

function Trend({ data }: { data: Overview }) {
  const max = Math.max(1, ...data.daily.map((day) => day.total_turns))
  return <div className="trend">
    <div className="legend"><span><i />对话轮次</span><span><i className="failed-key" />失败轮次</span></div>
    <div className="chart" role="list" aria-label="对话与失败轮次日趋势">
      {data.daily.map(({ day, total_turns, failed_turns }, index) => <div role="listitem" className="chart-day" key={day}
        title={`${day}：${total_turns} 轮对话，${failed_turns} 轮失败`}
        aria-label={`${day}：${total_turns} 轮对话，${failed_turns} 轮失败`}>
        <div className="bars" aria-hidden="true">
          <i style={{ height: `${(total_turns / max) * 100}%` }} />
          <i style={{ height: `${(failed_turns / max) * 100}%` }} />
        </div>
        <span aria-hidden="true">{data.daily.length <= 7 || index % 5 === 0 || index === data.daily.length - 1 ? day.slice(5) : "\u00a0"}</span>
      </div>)}
    </div>
  </div>
}
