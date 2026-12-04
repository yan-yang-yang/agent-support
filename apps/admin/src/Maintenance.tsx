import { RefreshCw } from "lucide-react"
import { useState } from "react"

import { adminPost, type StationFault, useAdminData } from "./api"
import { Card, dateTime, Empty, integer, RequestStatus, Table } from "./components"

export function MaintenancePage({ token }: { token: string }) {
  const state = useAdminData<StationFault[]>("/station-faults", token)
  const [pending, setPending] = useState<string | null>(null)
  const [message, setMessage] = useState<{ text: string; error: boolean } | null>(null)

  async function resolve(fault: StationFault) {
    if (pending) return
    setPending(fault.id)
    setMessage(null)
    try {
      await adminPost<StationFault>(`/station-faults/${encodeURIComponent(fault.id)}/resolve`, token)
      setMessage({ text: `已完成 ${fault.station_name} 的维修处理。`, error: false })
      state.reload()
    } catch (error) {
      setMessage({ text: error instanceof Error ? error.message : "维修状态更新失败。", error: true })
    } finally {
      setPending(null)
    }
  }

  return <>
    <div className="page-heading">
      <div><h1>设备维修</h1><p>同一网点 24 小时内收到 3 位不同用户反馈后自动停用。</p></div>
      <button type="button" className="control" onClick={state.reload} disabled={state.loading || Boolean(pending)}>
        <RefreshCw size={15} aria-hidden="true" />刷新
      </button>
    </div>
    {message && <p className={message.error ? "is-error" : undefined} role={message.error ? "alert" : "status"}>{message.text}</p>}
    <Card>
      <RequestStatus {...state} retry={state.reload} />
      {state.data && (state.data.length ? <Table>
        <thead><tr>{["网点", "设备状态", "24 小时上报人数", "首次上报", "最近上报", "处理"].map((label) => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{state.data.map((fault) => <tr key={fault.id}>
          <td>{fault.station_name}</td>
          <td><span className={`pill ${fault.status === "unavailable" ? "red" : "amber"}`}>{fault.status === "unavailable" ? "已停用 · 待维修" : "疑似故障 · 待检修"}</span></td>
          <td>{integer(fault.reporter_count)}</td>
          <td>{dateTime(fault.first_reported_at)}</td>
          <td>{dateTime(fault.last_reported_at)}</td>
          <td><button type="button" className="control" disabled={Boolean(pending)} onClick={() => void resolve(fault)}>
            {pending === fault.id ? "正在更新…" : "标记已维修"}
          </button></td>
        </tr>)}</tbody>
      </Table> : <Empty>暂无待检修设备。</Empty>)}
    </Card>
  </>
}
