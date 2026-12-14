import { useEffect, useRef } from "react"
import { Pause, RotateCcw } from "lucide-react"

import { BusinessCard } from "@/components/chat/BusinessCard"
import { ClarificationCard } from "@/components/chat/ClarificationCard"
import { ProgressStrip } from "@/components/chat/ProgressStrip"
import type { ChatMessage } from "@/types/chat"

interface MessageListProps {
  messages: ChatMessage[]
  onReply: (text: string) => void
  replyDisabled: boolean
}

export function MessageList({ messages, onReply, replyDisabled }: MessageListProps) {
  const viewportRef = useRef<HTMLDivElement>(null)
  const stickToBottomRef = useRef(true)
  const reviewMessageId = latestReviewCandidate(messages)
  const latestMessage = messages[messages.length - 1]
  const ticketId = latestMessage?.card && "ticketId" in latestMessage.card ? latestMessage.card.ticketId : undefined

  useEffect(() => {
    const viewport = viewportRef.current
    if (!viewport || !stickToBottomRef.current) return
    viewport.scrollTop = viewport.scrollHeight
  }, [messages])

  return (
    <div
      ref={viewportRef}
      className="chat-scroll flex-1 overflow-y-auto px-4 pb-[108px] pt-5"
      onScroll={(event) => {
        const viewport = event.currentTarget
        stickToBottomRef.current = viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 120
      }}
    >
      <div className="space-y-5">
        {messages.map((message) =>
          message.role === "user" ? (
            <div key={message.id} className="flex animate-message-in justify-end">
              <div className="max-w-[78%] rounded-[18px] rounded-br-[4px] bg-primary px-4 py-3 text-[15px] leading-[23px] text-white shadow-sm">
                {message.content}
              </div>
            </div>
          ) : (
            <article key={message.id} className="max-w-[92%] animate-message-in space-y-3" aria-live="off">
              {message.progress ? <ProgressStrip steps={message.progress} /> : null}
              {message.card?.kind === "clarification" && message.card.prompt ? null : message.content ? (
                <div className="inline-block rounded-[18px] rounded-bl-[4px] border border-border bg-white px-4 py-3 text-[15px] leading-[23px] text-foreground shadow-sm">
                  {message.content}
                  {message.streaming ? <span className="ml-1 inline-block h-[15px] w-[3px] animate-cursor bg-primary align-middle" /> : null}
                </div>
              ) : (
                <div className="inline-flex items-center gap-1 rounded-[18px] rounded-bl-[4px] border border-border bg-white px-4 py-3 shadow-sm" aria-label="AI 正在处理">
                  <TypingDot delay="0ms" />
                  <TypingDot delay="120ms" />
                  <TypingDot delay="240ms" />
                </div>
              )}
              {message.card ? (
                <BusinessCard
                  data={message.card}
                  onRequestReview={message.id === reviewMessageId ? onReply : undefined}
                  onClarify={message === latestMessage && !replyDisabled && !message.streaming ? onReply : undefined}
                  reviewDisabled={replyDisabled}
                />
              ) : null}
              {message.card && (message.card.kind === "rental" || message.card.kind === "billing") && message.card.review ? (
                <ClarificationCard
                  data={message.card.review}
                  onReply={message === latestMessage && !replyDisabled && !message.streaming ? onReply : undefined}
                />
              ) : null}
              {message === latestMessage && !message.streaming && ticketId ? (
                <button type="button" disabled={replyDisabled} onClick={() => onReply("查看工单 " + ticketId)}
                  className="inline-flex min-h-10 items-center gap-1.5 rounded-full border border-blue-200 bg-white px-3 text-sm font-medium text-[#236bc8]">
                  查看工单进度
                </button>
              ) : null}
              {message === latestMessage && !message.streaming && (message.canPause || !!message.pausedTasks?.length) ? (
                <div className="flex flex-wrap gap-2" role="group" aria-label="会话任务">
                  {message.pausedTasks?.map((label) => (
                    <button key={label} type="button" disabled={replyDisabled}
                      className="inline-flex min-h-10 items-center gap-1.5 rounded-full border border-blue-200 bg-white px-3 text-sm font-medium text-[#236bc8] active:bg-blue-50"
                      onClick={() => onReply("继续" + label)}>
                      <RotateCcw aria-hidden="true" className="size-3.5" />继续{label}
                    </button>
                  ))}
                  {message.canPause && (
                    <button type="button" disabled={replyDisabled} onClick={() => onReply("稍后处理")}
                      className="inline-flex min-h-10 items-center gap-1 rounded-full px-3 text-sm text-[#526173] active:bg-white">
                      <Pause aria-hidden="true" className="size-3.5" />稍后处理
                    </button>
                  )}
                </div>
              ) : null}
              {!message.streaming && message.content ? (
                <span className="sr-only" role="status" aria-live="polite">
                  AI 回复已完成
                </span>
              ) : null}
            </article>
          ),
        )}
      </div>
    </div>
  )
}

function latestReviewCandidate(messages: ChatMessage[]) {
  for (let index = messages.length - 1; index >= 0; index--) {
    const message = messages[index]
    if (message.role === "assistant") {
      if (message.id.startsWith("assistant-")) continue
      return message.id
    }
    if (message.content.trim().replace(/[。.!！]+$/, "").trim() !== "确认提交复核") return undefined
  }
  return undefined
}

function TypingDot({ delay }: { delay: string }) {
  return <span className="size-1.5 animate-bounce rounded-full bg-[#8c98a4]" style={{ animationDelay: delay }} />
}
