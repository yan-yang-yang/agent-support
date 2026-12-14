import { ClipboardCheck, Clock3, Info, MapPin, Navigation, ReceiptText } from "lucide-react"

import { ClarificationCard } from "@/components/chat/ClarificationCard"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import type { BusinessCardData, InvestigationCardData, MaintenanceReportCardData } from "@/types/chat"

interface BusinessCardProps {
  data: BusinessCardData
  onRequestReview?: (text: string) => void
  onClarify?: (text: string) => void
  reviewDisabled?: boolean
}

const REVIEW_CONFIRMATION_TEXT = "确认提交复核"
const investigationStatus: Record<InvestigationCardData["outcome"], { label: string; className: string }> = {
  review_available: { label: "可申请复核", className: "bg-[#fff4e5] text-[#9d5f06]" },
  resolved: { label: "已查明", className: "bg-[#eaf4ff] text-primary" },
  evidence_missing: { label: "待核实", className: "bg-[#f4f7f9] text-[#5e6b78]" },
  review_submitted: { label: "已提交复核", className: "bg-[#e8f7f4] text-[#106b57]" },
}
const maintenanceStatus: Record<MaintenanceReportCardData["status"], { label: string; className: string }> = {
  suspected: { label: "疑似故障 · 待检修", className: "bg-[#fff4e5] text-[#9d5f06]" },
  unavailable: { label: "暂时停用 · 待维修", className: "bg-[#fff4e5] text-[#9d5f06]" },
  resolved: { label: "已处理", className: "bg-[#e8f7f4] text-[#106b57]" },
  not_recorded: { label: "待重新提交", className: "bg-[#f4f7f9] text-[#5e6b78]" },
}

export function BusinessCard({ data, onRequestReview, onClarify, reviewDisabled }: BusinessCardProps) {
  if (data.kind === "clarification") {
    return <ClarificationCard data={data} onReply={onClarify} />
  }
  if (data.kind === "stations" && data.stations.length === 0) {
    return null
  }

  if (data.kind === "maintenance_report") {
    const status = maintenanceStatus[data.status]
    return (
      <Card>
        <CardContent>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-sm font-semibold">
              <ClipboardCheck aria-hidden="true" className="size-4 shrink-0 text-primary" />
              设备反馈
            </h3>
            <span className={`rounded-md px-2 py-0.5 text-xs font-medium ${status.className}`}>{status.label}</span>
          </div>
          {data.station ? <p className="mt-2 text-sm text-[#5e6b78]">{data.station}</p> : null}
        </CardContent>
      </Card>
    )
  }

  if (data.kind === "investigation") {
    const status = investigationStatus[data.outcome]
    return (
      <Card className="animate-message-in">
        <CardContent>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-sm font-semibold">
              <ClipboardCheck aria-hidden="true" className="size-4 shrink-0 text-primary" />
              {data.title}
            </h3>
            <span className={`rounded-md px-2 py-0.5 text-xs font-medium ${status.className}`}>{status.label}</span>
          </div>
          <dl className="space-y-2.5 text-sm">
            {data.orderId ? <DataRow label="订单号" value={data.orderId} mono /> : null}
            {data.facts.map(({ label, value }, index) => (
              <DataRow key={`${label}-${index}`} label={label} value={value} />
            ))}
            {data.ticketId ? <DataRow label="复核工单号" value={data.ticketId} mono strong /> : null}
          </dl>
          {data.outcome === "review_available" && onRequestReview ? (
            <div className="mt-3 grid grid-cols-2 gap-2">
              <Button type="button" className="h-11 px-2" disabled={reviewDisabled}
                onClick={() => onRequestReview(REVIEW_CONFIRMATION_TEXT)}>
                {REVIEW_CONFIRMATION_TEXT}
              </Button>
              <Button type="button" variant="outline" className="h-11 px-2" disabled={reviewDisabled}
                onClick={() => onRequestReview("先不提交")}>
                先不提交
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>
    )
  }

  if (data.kind === "rental") {
    return (
      <Card className="animate-message-in">
        <CardContent>
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold">
              <Clock3 className="size-4 text-[#e79a2d]" />
              进行中订单
            </div>
            <span className="rounded-md bg-[#fff4e5] px-2 py-0.5 text-xs font-medium text-[#d58716]">{data.status}</span>
          </div>
          <dl className="space-y-2.5 text-sm">
            {data.orderId ? <DataRow label="订单号" value={data.orderId} mono /> : null}
            <DataRow label="借出时间" value={data.startedAt} mono />
            {data.returnStation ? <DataRow label="还伞网点" value={data.returnStation} />
              : data.station ? <DataRow label="借出网点" value={data.station} /> : null}
            <DataRow label="当前费用" value={data.fee} strong mono />
            {data.ticketId ? <DataRow label="工单号" value={data.ticketId} mono strong /> : null}
          </dl>
          <div className="my-3 h-px bg-border" />
          <div className="flex items-start gap-2.5 rounded-xl bg-[#eaf4ff] p-3 text-[13px] font-medium leading-[19px]">
            <Info className="mt-0.5 size-4 shrink-0 text-primary" />
            <span>{data.returnTip ?? "请用力推入伞桩并等待提示音；若当前网点已满，可查询附近有空位的网点。"}</span>
          </div>
        </CardContent>
      </Card>
    )
  }

  if (data.kind === "billing") {
    return (
      <Card className="animate-message-in">
        <CardContent>
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold">
            <ReceiptText className="size-4 text-primary" />
            计费明细
          </div>
          <div className="mb-3 rounded-xl bg-[#f4f7f9] px-3 py-2 text-xs text-[#5e6b78]">
            订单号 <span className="font-mono text-foreground">{data.orderId}</span> · 使用 {data.duration}
          </div>
          <dl className="space-y-2.5 text-sm">
            <DataRow label="基础使用费" value={data.baseFee} mono />
            <DataRow label="超时费" value={data.overtimeFee} mono />
            <div className="h-px bg-border" />
            <DataRow label="合计" value={data.total} strong mono />
            {data.ticketId ? <DataRow label="复核工单号" value={data.ticketId} mono strong /> : null}
          </dl>
          <p className="mt-3 text-xs text-[#8c98a4]">金额来自模拟业务记录，AI 不会自行修改账单。</p>
        </CardContent>
      </Card>
    )
  }

  return (
    <div className="animate-message-in space-y-2.5">
      {data.stations.map((station, index) => (
        <Card key={station.name} className={index === 0 ? "border-[#cfe2f8]" : undefined}>
          <CardContent className="flex items-center gap-3 p-3.5">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-[#eaf4ff] text-primary">
              <MapPin className="size-[18px]" />
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <p className="truncate text-sm font-semibold">{station.name}</p>
                {index === 0 ? <span className="rounded bg-[#e8f7f4] px-1.5 py-0.5 text-[10px] font-semibold text-[#16866e]">最近</span> : null}
              </div>
              <p className="mt-1 text-xs text-[#5e6b78]">
                {station.distance} · 可借 {station.umbrellas} · 可还 {station.docks}
              </p>
            </div>
            <Navigation className="size-[18px] shrink-0 text-primary" />
          </CardContent>
        </Card>
      ))}
      <p className="px-1 text-[11px] text-[#8c98a4]">模拟数据 · 库存更新于刚刚</p>
    </div>
  )
}

function DataRow({ label, value, mono = false, strong = false }: { label: string; value: string; mono?: boolean; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className="text-[13px] text-[#5e6b78]">{label}</dt>
      <dd className={`min-w-0 break-words text-right ${mono ? "font-mono" : ""} ${strong ? "text-[15px] font-semibold" : "font-medium"}`}>{value}</dd>
    </div>
  )
}
