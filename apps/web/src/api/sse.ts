import { type MessageWire } from "@/api/client"
import { API_BASE_URL } from "@/api/config"
import type { BusinessCardData, ProgressStep } from "@/types/chat"

export type SupportStreamEvent =
  | { type: "card.expired"; data: { requestId: string } }
  | { type: "message.started"; data: { requestId: string; traceId: string; assistantId: string; message: MessageWire } }
  | { type: "progress.updated"; data: { steps: ProgressStep[] } }
  | { type: "assistant.delta"; data: { delta: string } }
  | { type: "tool.started"; data: { name: string } }
  | { type: "tool.completed"; data: { name: string; status: string; callId: string; errorCode?: string | null } }
  | { type: "business_card"; data: { card: BusinessCardData } }
  | { type: "assistant.completed"; data: { requestId: string; traceId: string; message: MessageWire } }

interface StreamMessageOptions {
  conversationId: string
  content: string
  requestId: string
  replyTo?: string
  signal: AbortSignal
  onEvent: (event: SupportStreamEvent) => void
}

export async function streamMessage(options: StreamMessageOptions): Promise<void> {
  const response = await fetch(`${API_BASE_URL}/conversations/${options.conversationId}/messages:stream`, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      "X-Request-ID": options.requestId,
    },
    body: JSON.stringify({ content: options.content, request_id: options.requestId, reply_to: options.replyTo }),
    signal: options.signal,
  })

  if (!response.ok || !response.body) {
    throw new Error(`SSE request failed: ${response.status}`)
  }
  await readSse(response.body, options.onEvent)
}

export async function readSse<Event>(body: ReadableStream<Uint8Array>, onEvent: (event: Event) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  function dispatch(block: string) {
    let eventName = ""
    const dataLines: string[] = []
    for (const line of block.split(/\r?\n/)) {
      if (line.startsWith("event:")) eventName = line.slice(6).trim()
      if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart())
    }
    if (eventName && dataLines.length) onEvent({ type: eventName, data: JSON.parse(dataLines.join("\n")) } as Event)
  }

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ""
      blocks.forEach(dispatch)
    }
    buffer += decoder.decode()
    if (buffer.trim()) dispatch(buffer)
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
}
