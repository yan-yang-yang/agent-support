import { API_BASE_URL } from "@/api/config"
import { readSse } from "@/api/sse"

const endpoint = `${API_BASE_URL}/admin/model-test`

export type ModelInfo = { provider: string; model: string }
export type ModelUsage = { inputTokens: number; outputTokens: number; totalTokens: number }
export type ModelTiming = { elapsedMs: number; firstTextMs: number | null; finishReason: string }

type ModelTestEvent =
  | { type: "model.started"; data: { requestId: string } }
  | { type: "model.delta"; data: { delta: string } }
  | { type: "model.usage"; data: ModelUsage }
  | { type: "model.completed"; data: ModelTiming }
  | { type: "model.failed"; data: { code: string; httpStatus: number | null; elapsedMs: number } }

async function request(token: string, signal: AbortSignal, prompt?: string) {
  const response = await fetch(endpoint, {
    method: prompt === undefined ? "GET" : "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      ...(prompt === undefined ? {} : { "Content-Type": "application/json", Accept: "text/event-stream" }),
    },
    body: prompt === undefined ? undefined : JSON.stringify({ prompt }),
    credentials: "omit",
    cache: "no-store",
    signal,
  })
  if (response.status === 401) throw new Error("管理员令牌无效。")
  if (response.status === 404) throw new Error("模型测试接口尚未启用，请确认本地 API 已加载管理员配置。")
  if (!response.ok) throw new Error(`请求失败（HTTP ${response.status}）。`)
  return response
}

export async function getModelInfo(token: string, signal: AbortSignal): Promise<ModelInfo> {
  const response = await request(token, signal)
  if (!response.headers.get("content-type")?.includes("application/json")) {
    throw new Error("模型测试接口未返回 JSON，请检查本地代理。")
  }
  return response.json()
}

export async function runModelTest(
  token: string,
  prompt: string,
  signal: AbortSignal,
  onEvent: (event: ModelTestEvent) => void,
) {
  const response = await request(token, signal, prompt)
  if (!response.body || !response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("模型测试接口未返回流式数据。")
  }
  let finished = false
  await readSse<ModelTestEvent>(response.body, (event) => {
    if (event.type === "model.completed" || event.type === "model.failed") finished = true
    onEvent(event)
  })
  if (!finished && !signal.aborted) throw new Error("模型流提前关闭，请重试。")
}
