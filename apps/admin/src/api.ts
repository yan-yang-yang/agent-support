import { useEffect, useState } from "react"

export interface Overview {
  total_turns: number
  completed_turns: number
  failed_turns: number
  cancelled_turns: number
  started_turns: number
  safe_fallback_turns: number
  total_tokens: number
  failure_rate: number | null
  safe_fallback_rate: number | null
  p95_duration_ms: number | null
  daily: { day: string; total_turns: number; failed_turns: number }[]
  scenarios: { scenario: string; total_turns: number }[]
}

export interface Trace {
  id: string
  request_id: string
  conversation_id: string
  scenario: string | null
  status: string
  error_code: string | null
  safe_fallback: boolean
  input_chars: number
  recent_message_count: number
  summary_used: boolean
  long_term_memory_count: number
  tool_call_count: number
  model_call_count: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  duration_ms: number | null
  created_at: string
}

export interface TracePage {
  items: Trace[]
  total: number
  page: number
  limit: number
}

interface Span {
  id: string
  status: string
  error_code: string | null
  latency_ms: number | null
  created_at: string
  completed_at: string | null
}

export interface TraceDetail {
  trace: Trace
  tool_spans: (Span & { name: string; retryable: boolean; reason?: string | null })[]
  model_spans: (Span & { provider: string; model: string; total_tokens: number })[]
  decision?: { outcome: string; reason: string; planning_rounds: number } | null
  routing?: { source: "rule" | "model" | "fallback"; action: string; slots: string[]; fallback_code: string | null } | null
}

export interface EvalRun {
  id: string
  suite: string
  created_at: string
  total: number
  passed: number
  pass_rate: number | null
  mode: "agent" | "full_reply"
  model_provider: string | null
  model: string | null
}

export interface EvalDetail extends EvalRun {
  results: {
    case_id: string
    description: string | null
    expected_scenario: string | null
    actual_scenario: string
    required_tools: string[]
    forbidden_tools: string[]
    executed_tools: string[]
    expected_safe_fallback: boolean | null
    actual_safe_fallback: boolean | null
    passed: boolean
    failures: string[]
    issues: {
      stage: "agent" | "model" | "reply" | "pipeline"
      code: string
      message: string
    }[]
    reply: {
      content: string
      fallback_reason: string | null
      trace: TraceDetail | null
    } | null
  }[]
}

export interface StationFault {
  id: string
  station_id: string
  station_name: string
  status: "suspected" | "unavailable" | "resolved"
  reporter_count: number
  first_reported_at: string
  last_reported_at: string
}

async function adminRequest<T>(path: string, token: string, method: "GET" | "POST", signal?: AbortSignal, body?: object): Promise<T> {
  const response = await fetch(`/api/v1/admin${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, Accept: "application/json", ...(body && { "Content-Type": "application/json" }) },
    body: body ? JSON.stringify(body) : undefined,
    credentials: "omit",
    cache: "no-store",
    signal,
  })
  if (response.status === 401) throw new Error("管理员令牌无效，请重新登录。")
  if (response.status === 409) throw new Error("记录已更新，请刷新后重新核对。")
  if (response.status === 404) throw new Error("资源不存在，或管理 API 尚未启用。")
  if (!response.ok) throw new Error(`请求失败（${response.status}），请重试。`)
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("未收到管理 API 的 JSON 响应，请检查服务代理。")
  }
  return response.json() as Promise<T>
}

export function adminGet<T>(path: string, token: string, signal?: AbortSignal): Promise<T> {
  return adminRequest<T>(path, token, "GET", signal)
}

export function adminPost<T>(path: string, token: string, body?: object): Promise<T> {
  return adminRequest<T>(path, token, "POST", undefined, body)
}

type Result<T> = { data: T; error?: never } | { data?: never; error: string }

export function useAdminData<T>(path: string, token: string) {
  const [revision, setRevision] = useState(0)
  const [state, setState] = useState<{ path: string; token: string; revision: number; result: Result<T> }>()
  useEffect(() => {
    const controller = new AbortController()
    adminGet<T>(path, token, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setState({ path, token, revision, result: { data } })
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          const message = error instanceof Error ? error.message : "读取失败"
          setState({ path, token, revision, result: { error: message } })
        }
      })
    return () => controller.abort()
  }, [path, token, revision])
  const result = state?.path === path && state.token === token && state.revision === revision
    ? state.result
    : undefined
  return {
    data: result?.data,
    error: result?.error,
    loading: !result,
    reload: () => setRevision((value) => value + 1),
  }
}
