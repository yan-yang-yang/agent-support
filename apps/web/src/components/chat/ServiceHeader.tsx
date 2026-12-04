import { FlaskConical, History, Umbrella } from "lucide-react"

import { DemoScenarioChooser } from "@/components/dev/DemoScenarioChooser"
import { Button } from "@/components/ui/button"

interface ServiceHeaderProps {
  disabled?: boolean
  userName?: string
  activeProfile?: string
  onOpenHistory: () => void
}

export function ServiceHeader({ disabled = false, userName, activeProfile, onOpenHistory }: ServiceHeaderProps) {
  return (
    <header className="safe-top z-20 flex min-h-[58px] shrink-0 items-center justify-between border-b border-border bg-white px-4">
      <div className="flex min-w-0 items-center gap-2">
        <div className="flex size-8 shrink-0 items-center justify-center rounded-[10px] bg-primary text-white shadow-sm">
          <Umbrella aria-hidden="true" className="size-[18px]" />
        </div>
        <div className="min-w-0">
          <h1 className="truncate text-[15px] font-semibold leading-5 tracking-tight text-foreground">公共雨伞智能客服</h1>
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="size-1.5 shrink-0 rounded-full bg-[#16866e]" aria-hidden="true" />
            <span className="truncate text-[11px] font-medium leading-[14px] text-[#5e6b78]">
              AI 在线{userName ? ` · ${userName}` : ""}
            </span>
          </div>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1">
        {import.meta.env.DEV && (
          <>
            <DemoScenarioChooser activeProfile={activeProfile} disabled={disabled} />
            <Button asChild variant="ghost" size="sm" className="h-11 gap-1 px-2 text-[#5e6b78]">
              <a href="/model-test" aria-label="模型测试" title="模型测试">
                <FlaskConical aria-hidden="true" className="size-4" />
                <span className="hidden min-[420px]:inline">模型测试</span>
              </a>
            </Button>
          </>
        )}
        <Button
          type="button"
          variant="ghost"
          size="icon"
          aria-label="历史会话"
          onClick={onOpenHistory}
          disabled={disabled}
          className="rounded-full text-[#5e6b78]"
        >
          <History className="size-5" />
        </Button>
      </div>
    </header>
  )
}
