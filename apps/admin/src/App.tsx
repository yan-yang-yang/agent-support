import { Activity, ChartNoAxesCombined, ClipboardCheck, LogOut, ShieldCheck, Tickets, Umbrella, Wrench } from "lucide-react"
import { useState, type FormEvent } from "react"
import { Link, Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom"
import { adminGet, type Overview } from "./api"
import { Card, Empty, Main } from "./components"
import { OverviewPage } from "./Overview"
import { QualityDetailPage, QualityPage } from "./Quality"
import { TraceDetailPage, TracesPage } from "./Traces"
import { MaintenancePage } from "./Maintenance"
import { TicketsPage } from "./Tickets"

const navItems = [
  { path: "/overview", label: "客服概览", icon: ChartNoAxesCombined },
  { path: "/tickets", label: "工单中心", icon: Tickets },
  { path: "/traces", label: "调用链 Trace", icon: Activity },
  { path: "/quality", label: "客服质量", icon: ClipboardCheck },
  { path: "/maintenance", label: "设备维修", icon: Wrench },
]

function Brand() {
  return <div className="brand">
    <span className="brand-icon"><Umbrella size={20} aria-hidden="true" /></span>
    <div><strong>雨伞运营台</strong><span>公共雨伞</span></div>
  </div>
}

function Login({ onLogin }: { onLogin: (token: string) => void }) {
  const [value, setValue] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !value.trim()) return
    const token = value.trim()
    setBusy(true)
    setError("")
    try {
      await adminGet<Overview>("/overview?days=1", token)
      onLogin(token)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "登录失败，请重试。")
    } finally {
      setBusy(false)
    }
  }
  return <main className="login-screen">
    <Card className="login-panel">
      <Brand />
      <h1>管理员登录</h1>
      <p>输入当前环境配置的管理员令牌。</p>
      <form onSubmit={submit} className="login-form">
        <label htmlFor="admin-token">管理员令牌</label>
        <input id="admin-token" className="control" type="password" autoComplete="off"
          value={value} onChange={(event) => setValue(event.target.value)} required />
        {error && <p className="is-error" role="alert">{error}</p>}
        <button className="control primary" disabled={busy || !value.trim()}>
          {busy ? "正在验证…" : "登录运营台"}
        </button>
      </form>
    </Card>
  </main>
}

export function App() {
  const [token, setToken] = useState("")
  const { pathname } = useLocation()
  if (!token) return <Login onLogin={setToken} />
  const activeNav = navItems.find(({ path }) => pathname === path || pathname.startsWith(`${path}/`))
  return <div className="admin-layout">
    <aside className="sidebar">
      <Link to="/overview" aria-label="雨伞运营台首页"><Brand /></Link>
      <nav aria-label="运营台导航" className="main-nav">
        <span className="nav-group">客服监测</span>
        {navItems.map(({ path, label, icon: Icon }) => <NavLink key={path} to={path}>
          <Icon size={17} aria-hidden="true" />{label}
        </NavLink>)}
      </nav>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumb"><span>客服监测</span><span>/</span><strong>{activeNav?.label ?? "客服概览"}</strong></div>
        <div className="header-actions">
          <span className="access-label"><ShieldCheck size={15} aria-hidden="true" /> 管理员</span>
          <button className="control" onClick={() => setToken("")}><LogOut size={14} aria-hidden="true" />退出</button>
        </div>
      </header>
      <Main>
        <Routes>
          <Route index element={<Navigate to="/overview" replace />} />
          <Route path="/overview" element={<OverviewPage token={token} />} />
          <Route path="/tickets" element={<TicketsPage token={token} />} />
          <Route path="/traces" element={<TracesPage token={token} />} />
          <Route path="/traces/:traceId" element={<TraceDetailPage token={token} />} />
          <Route path="/quality" element={<QualityPage token={token} />} />
          <Route path="/quality/:runId" element={<QualityDetailPage token={token} />} />
          <Route path="/maintenance" element={<MaintenancePage token={token} />} />
          <Route path="*" element={<Card><Empty>页面不存在。<Link to="/overview">返回客服概览</Link></Empty></Card>} />
        </Routes>
      </Main>
    </div>
  </div>
}
