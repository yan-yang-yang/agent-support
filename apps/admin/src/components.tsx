import { clsx } from "clsx"
import { Activity, AlertCircle, CircleHelp, RefreshCw } from "lucide-react"
import type { ComponentProps, ReactNode } from "react"
import { twMerge } from "tailwind-merge"

function cn(...values: Parameters<typeof clsx>) {
  return twMerge(clsx(...values))
}

// Layout, card and table patterns adapted from satnaing/shadcn-admin (MIT).
export function Main({ className, ...props }: ComponentProps<"main">) {
  return <main data-layout="auto" className={cn("main-content px-4 py-6", className)} {...props} />
}

export function Card({ className, ...props }: ComponentProps<"section">) {
  return <section data-slot="card" className={cn("panel flex flex-col rounded-xl border", className)} {...props} />
}

export function Table({ className, ...props }: ComponentProps<"table">) {
  return <div data-slot="table-container" className="relative w-full overflow-x-auto">
    <table data-slot="table" className={cn("data-table w-full caption-bottom text-sm", className)} {...props} />
  </div>
}

export function PanelHeading({ title, detail, action }: { title: string; detail?: string; action?: ReactNode }) {
  return <div className="panel-heading">
    <div><h2>{title}</h2>{detail && <p>{detail}</p>}</div>
    {action}
  </div>
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><CircleHelp size={21} aria-hidden="true" /><p>{children}</p></div>
}

export function RequestStatus({ loading, error, retry }: { loading: boolean; error?: string; retry: () => void }) {
  if (loading) return <div className="empty" role="status"><Activity size={21} aria-hidden="true" />正在读取数据…</div>
  if (error) return <div className="empty is-error" role="alert">
    <AlertCircle size={21} aria-hidden="true" />{error}
    <button className="control" onClick={retry}><RefreshCw size={14} /> 重试</button>
  </div>
  return null
}

export function PeriodSelect({ days, onChange }: { days: number; onChange: (days: number) => void }) {
  return <label className="filter">
    <span>统计时间</span>
    <select className="control" value={days} onChange={(event) => onChange(Number(event.target.value))}>
      <option value={1}>今天</option><option value={7}>近 7 天</option><option value={30}>近 30 天</option>
    </select>
  </label>
}

export const scenarios: Record<string, string> = {
  ticket_progress: "工单跟进",
  pickup_charge: "未取伞计费",
  return_overcharge: "还伞后继续计费",
  return_pending: "归还未关单核查",
  duplicate_payment: "疑似重复扣款",
  borrow_unavailable: "有伞却借不出",
  return_failure: "还伞失败",
  billing_dispute: "计费争议",
  nearby_station: "附近网点",
  profile_update: "用户偏好",
  unknown: "其他咨询",
  unclassified: "尚未识别",
}

export function scenarioName(value: string | null) {
  return value ? scenarios[value] ?? value : scenarios.unclassified
}

const decisionNames = new Map([
  ["ticket_feedback", "已反馈工单"],
  ["ticket_lookup", "查询工单"],
  ["task_paused", "已暂停"],
  ["task_resumed", "已恢复"],
  ["task_unavailable", "无待恢复事项"],
  ["review_available", "可申请复核"],
  ["resolved", "已查明"],
  ["evidence_missing", "证据不足"],
  ["review_submitted", "已提交复核"],
  ["review_cancelled", "已取消提交"],
  ["no_fault_report", "未登记设备故障"],
  ["needs_return", "需继续归还"],
  ["confirmation_required", "待用户确认"],
  ["needs_clarification", "待补充信息"],
])

export function decisionName(value: string) {
  return decisionNames.get(value) ?? value
}

export const statuses: Record<string, { label: string; tone: string }> = {
  started: { label: "处理中", tone: "blue" },
  completed: { label: "已完成", tone: "green" },
  success: { label: "成功", tone: "green" },
  failed: { label: "失败", tone: "red" },
  error: { label: "失败", tone: "red" },
  denied: { label: "已拦截", tone: "amber" },
  cancelled: { label: "已取消", tone: "slate" },
}

export function Status({ value }: { value: string }) {
  const status = statuses[value]
  return <span className={`pill ${status?.tone ?? "slate"}`}>{status?.label ?? value}</span>
}

const dateFormat = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
})
const numberFormat = new Intl.NumberFormat("zh-CN")
const percentFormat = new Intl.NumberFormat("zh-CN", { style: "percent", maximumFractionDigits: 1 })

export const dateTime = (value: string) => dateFormat.format(new Date(value))
export const integer = (value: number) => numberFormat.format(value)
export const percent = (value: number | null) => value === null ? "—" : percentFormat.format(value)
export const duration = (value: number | null) => value === null ? "—" : value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(2)} s`
