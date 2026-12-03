import { ArrowLeft, FlaskConical, LoaderCircle, Play, Square } from "lucide-react"
import { useEffect, useRef, useState, type FormEvent } from "react"

import { getModelInfo, runModelTest, type ModelInfo, type ModelUsage } from "@/api/model-test"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Textarea } from "@/components/ui/textarea"

const defaultPrompt = "只回复 OK，用于验证模型连接。"
const statusLabels = {
  idle: "等待测试",
  running: "正在生成",
  passed: "测试通过",
  failed: "测试失败",
  stopped: "已停止",
}
const providerErrors: Record<string, string> = {
  PROVIDER_TIMEOUT: "模型供应商请求超时。",
  PROVIDER_UNAVAILABLE: "暂时无法连接模型供应商。",
  PROVIDER_REQUEST_REJECTED: "供应商拒绝请求，请检查模型名、Key 权限或账户额度。",
  PROVIDER_STREAM_ERROR: "模型供应商返回了流式错误。",
  NO_TEXT_OUTPUT: "模型结束生成但没有返回文本。",
  INCOMPLETE_STREAM: "模型流在完成前中断。",
}

function timeLabel(value: number | null) {
  return value === null ? "—" : `${value.toLocaleString("zh-CN")} ms`
}

export function ModelTestScreen() {
  const [draftToken, setDraftToken] = useState("")
  const [token, setToken] = useState("")
  const [model, setModel] = useState<ModelInfo | null>(null)
  const [checking, setChecking] = useState(false)
  const [prompt, setPrompt] = useState(defaultPrompt)
  const [status, setStatus] = useState<keyof typeof statusLabels>("idle")
  const [output, setOutput] = useState("")
  const [error, setError] = useState("")
  const [usage, setUsage] = useState<ModelUsage | null>(null)
  const [elapsed, setElapsed] = useState<number | null>(null)
  const [firstText, setFirstText] = useState<number | null>(null)
  const [requestId, setRequestId] = useState("")
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])

  async function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const candidate = draftToken.trim()
    if (!candidate || controller.current) return
    const operation = new AbortController()
    controller.current = operation
    setChecking(true)
    setError("")
    try {
      setModel(await getModelInfo(candidate, operation.signal))
      setToken(candidate)
      setDraftToken("")
    } catch (reason) {
      if (!operation.signal.aborted) setError(reason instanceof Error ? reason.message : "无法验证管理员令牌。")
    } finally {
      if (controller.current === operation) controller.current = null
      setChecking(false)
    }
  }

  async function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!token || !prompt.trim() || controller.current) return
    const operation = new AbortController()
    controller.current = operation
    setStatus("running")
    setOutput("")
    setError("")
    setUsage(null)
    setElapsed(null)
    setFirstText(null)
    setRequestId("")
    try {
      await runModelTest(token, prompt.trim(), operation.signal, (event) => {
        if (controller.current !== operation) return
        switch (event.type) {
          case "model.started":
            setRequestId(event.data.requestId)
            break
          case "model.delta":
            setOutput((text) => text + event.data.delta)
            break
          case "model.usage":
            setUsage(event.data)
            break
          case "model.completed":
            setElapsed(event.data.elapsedMs)
            setFirstText(event.data.firstTextMs)
            setStatus("passed")
            break
          case "model.failed": {
            const { code, httpStatus, elapsedMs } = event.data
            setElapsed(elapsedMs)
            setError(`${providerErrors[code] ?? "模型调用失败。"} ${code}${httpStatus ? ` · HTTP ${httpStatus}` : ""}`)
            setStatus("failed")
            break
          }
        }
      })
    } catch (reason) {
      if (!operation.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "无法完成模型测试。")
        setStatus("failed")
      }
    } finally {
      if (controller.current === operation) controller.current = null
    }
  }

  function stop() {
    controller.current?.abort()
    controller.current = null
    setStatus("stopped")
  }

  const busy = status === "running"
  return (
    <div className="app-backdrop h-[100dvh] overflow-y-auto">
      <main className="safe-top mx-auto w-full max-w-3xl px-4 pb-8 sm:px-6">
        <div className="mb-5 flex items-center justify-between gap-4 border-b border-slate-300/65 py-4">
          <Button asChild variant="ghost" size="sm" className="-ml-2">
            <a href="/"><ArrowLeft aria-hidden="true" className="size-4" /> 返回 H5 客服</a>
          </Button>
          <span className="text-xs font-medium text-muted-foreground">本地开发</span>
        </div>
        <header className="mb-5 flex items-start gap-3">
          <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-primary text-primary-foreground">
            <FlaskConical aria-hidden="true" className="size-5" />
          </span>
          <div>
            <h1 className="text-xl font-semibold sm:text-2xl">模型测试</h1>
            <p className="mt-1 text-sm text-muted-foreground">直接调用配置的模型，检查流式回复、耗时和用量。</p>
          </div>
        </header>
        {model ? (
          <Card className="mb-4">
            <CardContent className="grid gap-3 sm:grid-cols-2">
              <div><p className="text-xs text-muted-foreground">供应商类型</p><p className="mt-1 break-all font-mono text-sm">{model.provider}</p></div>
              <div><p className="text-xs text-muted-foreground">测试模型</p><p className="mt-1 break-all font-mono text-sm">{model.model}</p></div>
            </CardContent>
          </Card>
        ) : (
          <Card className="mb-4">
            <CardContent>
              <form onSubmit={verify} className="grid gap-2">
                <label className="text-sm font-semibold" htmlFor="model-test-token">管理员令牌</label>
                <p className="text-xs text-muted-foreground">使用运营台的登录令牌。</p>
                <div className="flex flex-wrap items-center gap-2">
                  <input id="model-test-token" type="password" autoComplete="off" required maxLength={256}
                    value={draftToken} onChange={(event) => setDraftToken(event.target.value)}
                    className="min-w-0 flex-1 rounded-lg border border-input px-3 py-2 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring" />
                  <Button disabled={checking || !draftToken.trim()} size="sm">
                    {checking ? "正在验证…" : "加载模型配置"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>
        )}
        <Card className="mb-4">
          <CardContent>
            <form onSubmit={start} className="grid gap-3">
              <div className="flex items-center justify-between gap-2">
                <label htmlFor="model-test-prompt" className="font-semibold">提示词</label>
                <span className="text-xs tabular-nums text-muted-foreground">{prompt.length} / 500</span>
              </div>
              <Textarea id="model-test-prompt" className="min-h-24 resize-y" maxLength={500} required disabled={busy}
                value={prompt} onChange={(event) => setPrompt(event.target.value)} />
              <div className="flex flex-wrap items-center gap-3">
                <Button type="submit" disabled={!model || !prompt.trim() || busy}>
                  {busy ? <LoaderCircle aria-hidden="true" className="size-4 animate-spin" /> : <Play aria-hidden="true" className="size-4" />}
                  {busy ? "测试中…" : "开始测试"}
                </Button>
                {busy && <Button type="button" variant="outline" onClick={stop}><Square aria-hidden="true" className="size-4" />停止</Button>}
              </div>
            </form>
          </CardContent>
        </Card>
        <Card>
          <CardContent>
            <header className="mb-3 flex items-center justify-between gap-3">
              <h2 className="font-semibold">模型输出</h2>
              <span role="status" className="text-sm font-medium text-muted-foreground">{statusLabels[status]}</span>
            </header>
            {error && <p role="alert" className="mb-3 break-words rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}</p>}
            <pre id="model-test-output" className="min-h-20 whitespace-pre-wrap break-words rounded-xl bg-muted p-3 font-mono text-sm leading-relaxed">
              {output || (busy ? "等待模型回复…" : "模型的流式回复将显示在这里。")}
            </pre>
            <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
              <div><dt className="text-xs text-muted-foreground">总耗时</dt><dd>{timeLabel(elapsed)}</dd></div>
              <div><dt className="text-xs text-muted-foreground">首段文本</dt><dd>{timeLabel(firstText)}</dd></div>
              <div><dt className="text-xs text-muted-foreground">输入 / 输出 Token</dt><dd>{usage ? `${usage.inputTokens} / ${usage.outputTokens}` : "—"}</dd></div>
              <div><dt className="text-xs text-muted-foreground">总 Token</dt><dd>{usage?.totalTokens ?? "—"}</dd></div>
            </dl>
            {requestId && <p className="mt-3 break-all font-mono text-xs text-muted-foreground">{requestId}</p>}
          </CardContent>
        </Card>
      </main>
    </div>
  )
}
