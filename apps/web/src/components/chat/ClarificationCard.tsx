import { ChevronRight, ClipboardCheck } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import type { ClarificationCardData } from "@/types/chat"

interface ClarificationCardProps {
  data: ClarificationCardData
  onReply?: (text: string) => void
}

export function ClarificationCard({ data, onReply }: ClarificationCardProps) {
  const { title, prompt, hint, options = [], alternative } = data
  if (!prompt) return null

  const primary = options.length === 1 && alternative ? options[0] : undefined
  return (
    <Card aria-label={title}>
      <CardContent>
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <ClipboardCheck aria-hidden="true" className="size-4 shrink-0 text-primary" />
          {title}
        </h3>
        <p className="mt-2 text-[15px] leading-[23px]">{prompt}</p>
        {hint ? <p className="mt-1 text-sm leading-5 text-[#5e6b78]">{hint}</p> : null}
        {primary && alternative ? (
          <div className="mt-3 grid grid-cols-2 gap-2">
            <Button type="button" className="h-11 rounded-xl bg-[#236bc8] px-2 hover:bg-[#236bc8]" disabled={!onReply} onClick={() => onReply?.(primary.reply)}>
              {primary.label}
            </Button>
            <Button type="button" variant="outline" className="h-11 rounded-xl bg-white px-2" disabled={!onReply} onClick={() => onReply?.(alternative.reply)}>
              {alternative.label}
            </Button>
          </div>
        ) : options.length > 0 ? (
          <div className="mt-3 space-y-2">
            {options.map((option) => (
              <Button
                key={option.reply}
                type="button"
                variant="outline"
                className="h-auto min-h-11 w-full justify-between whitespace-normal rounded-xl bg-white px-3 py-2 text-left"
                disabled={!onReply}
                onClick={() => onReply?.(option.reply)}
              >
                <span className="min-w-0 break-words">
                  <span className="block">{option.label}</span>
                  {option.detail ? <span className="block text-xs text-[#5e6b78]">{option.detail}</span> : null}
                </span>
                <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-primary" />
              </Button>
            ))}
            {alternative ? (
              <Button type="button" variant="ghost" className="h-11 w-full" disabled={!onReply} onClick={() => onReply?.(alternative.reply)}>
                {alternative.label}
              </Button>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  )
}
