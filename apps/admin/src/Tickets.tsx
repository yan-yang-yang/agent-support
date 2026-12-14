import { RefreshCw } from "lucide-react"
import { useState, type FormEvent } from "react"
import { Link } from "react-router-dom"
import { adminPost, useAdminData } from "./api"
import { Card, dateTime, Empty, PanelHeading, RequestStatus, Table } from "./components"

const names = { open: "待处理", processing: "核查中", needs_info: "待补充", resolved: "已处理" }
type Status = keyof typeof names
const tones = { open: "amber", processing: "blue", needs_info: "red", resolved: "green" }
const categories = { return_failure: "还伞核查", billing_dispute: "费用复核", other: "其他" }
interface Ticket {
  id: string
  status: Status
  category: keyof typeof categories
  summary: string
  references: { order_id?: string; station_id?: string; trace_id?: string; conversation_id?: string }
  customer_confirmed: boolean
  next_event?: "receipt" | "settle" | null
  events: { at: string; status: Status; operator: string; reply: string; note: string }[]
}

export function TicketsPage({ token }: { token: string }) {
  const state = useAdminData<Ticket[]>("/tickets", token)
  const [filter, setFilter] = useState("")
  const [query, setQuery] = useState("")
  const [selected, setSelected] = useState("")
  const [notice, setNotice] = useState("")
  const [simulating, setSimulating] = useState(false)
  const rows = state.data ?? []
  const visible = rows.filter(row => (!filter || row.status === filter) &&
    [row.id, row.references.order_id, row.references.station_id].join(" ").toLowerCase().includes(query.trim().toLowerCase()))
  const current = visible.find(row => row.id === selected) ?? visible[0]
  async function simulate(item: Ticket) {
    if (simulating || !item.next_event) return
    setSimulating(true)
    try {
      await adminPost(`/tickets/${encodeURIComponent(item.id)}/simulate?stage=${item.next_event}&version=${item.events.length}`, token)
      setNotice("模拟事件已写入，可以在 H5 查询最新进度。")
      state.reload()
    } catch (reason) {
      setNotice(reason instanceof Error ? reason.message : "模拟失败，请刷新后重试。")
    } finally {
      setSimulating(false)
    }
  }
  return <>
    <div className="page-heading">
      <div><h1>工单中心</h1><p>跟进归还与计费争议，客户可在 H5 查询处理结果。</p></div>
      <button className="control" onClick={state.reload} disabled={state.loading}><RefreshCw size={15} />刷新</button>
    </div>
    {notice && <p role="status" className="mb-3 text-sm text-emerald-800">{notice}</p>}
    <Card>
      <div className="filter-bar">
        {["", ...Object.keys(names)].map(value => (
          <button key={value} className={filter === value ? "control primary" : "control quiet"}
            aria-pressed={filter === value} onClick={() => setFilter(value)}>
            {value ? names[value as Status] : "全部"} {rows.filter(row => !value || row.status === value).length}
          </button>
        ))}
        <input type="search" className="control ml-auto" placeholder="工单号 / 订单号 / 网点编号" aria-label="搜索工单"
          value={query} onChange={event => setQuery(event.target.value)} />
      </div>
      <RequestStatus {...state} retry={state.reload} />
      {state.data && (visible.length ? <Table>
        <thead><tr>{["工单号", "类型", "关联订单", "网点编号", "状态", "最近更新", "操作"].map(label => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{visible.map(row => (
          <tr key={row.id} className={current?.id === row.id ? "bg-blue-50" : ""}>
            <td className="mono">{row.id}</td><td>{categories[row.category]}</td>
            <td>{row.references.order_id ?? "—"}</td><td>{row.references.station_id ?? "待核实"}</td>
            <td><span className={`pill ${tones[row.status]}`}>{row.customer_confirmed ? "客户已确认" : names[row.status]}</span></td>
            <td>{dateTime(row.events[row.events.length - 1].at)}</td>
            <td><button className="text-link" onClick={() => { setSelected(row.id); setNotice("") }}>查看详情</button></td>
          </tr>
        ))}</tbody>
      </Table> : <Empty>没有符合条件的工单。</Empty>)}
    </Card>
    {current && <div className="details-grid">
      <Card>
        <PanelHeading title="处理记录" detail={current.id} />
        <div className="space-y-3 px-5 py-4 text-sm">
          <p className="wrap">{current.summary}</p>
          {current.references.trace_id && <Link className="text-blue-700" to={`/traces/${current.references.trace_id}`}>查看建单 Trace →</Link>}
          {current.next_event && <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 p-3">
            <span className="text-xs text-slate-600">仅限本次演示订单</span>
            <button className="control" disabled={simulating} onClick={() => void simulate(current)}>
              {current.next_event === "receipt" ? "模拟设备补报" : "模拟关单与扣款"}
            </button>
          </div>}
          {current.events.slice().reverse().map((item, i) => <div className="space-y-1 border-t border-slate-100 pt-3" key={i}>
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span className={`pill ${tones[item.status]}`}>{names[item.status]}</span>{item.operator} · {dateTime(item.at)}
            </div>
            <p className="wrap">{item.reply}</p>
            {item.note && <p className="wrap rounded-md bg-amber-50 p-2 text-xs text-amber-900">内部备注 · {item.note}</p>}
          </div>)}
        </div>
      </Card>
      <Card>
        <PanelHeading title="处理工单" detail="仅更新工单，不会停止计费、执行退款或解除设备停用。" />
        {current.status === "resolved"
          ? <Empty>{current.customer_confirmed ? "客户已确认解决。" : "已发送处理结果，等待客户反馈。"}</Empty>
          : <TicketForm key={current.id} token={token} item={current} done={() => {
              setNotice(`已更新 ${current.id}，客户可查询最新回复。`)
              state.reload()
            }} />}
      </Card>
    </div>}
  </>
}

function TicketForm({ token, item, done }: { token: string; item: Ticket; done: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = new FormData(event.currentTarget)
    if (!String(form.get("operator")).trim() || !String(form.get("reply")).trim()) {
      setError("请填写处理人和客户可见的回复。")
      return
    }
    setBusy(true)
    try {
      await adminPost(`/tickets/${encodeURIComponent(item.id)}/process`, token,
        { ...Object.fromEntries(form), version: item.events.length })
      done()
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "暂时无法保存。")
    } finally {
      setBusy(false)
    }
  }
  return <form className="grid gap-3 p-5" onSubmit={submit}>
    <div className="grid grid-cols-2 gap-3">
      <label className="filter">处理人<input className="control min-w-0" required maxLength={48} name="operator" placeholder="姓名或工号" /></label>
      <label className="filter">更新状态<select className="control" name="status">
        <option value="processing">核查中</option><option value="needs_info">待补充</option><option value="resolved">已处理</option>
      </select></label>
    </div>
    <label className="filter">对客回复<textarea name="reply" required className="control" rows={3} maxLength={500} placeholder="请说明核查进度或处理结果" /></label>
    <label className="filter">内部备注<textarea name="note" className="control" rows={2} maxLength={500} placeholder="仅运营可见" /></label>
    {error && <p role="alert" className="is-error">{error}</p>}
    <button className="control primary" disabled={busy}>保存并更新进度</button>
  </form>
}
