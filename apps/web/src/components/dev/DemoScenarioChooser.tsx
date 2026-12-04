import { Button } from "@/components/ui/button"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet"
import { DEMO_SCENARIOS } from "@/lib/demoScenarios"

interface DemoScenarioChooserProps {
  activeProfile?: string
  disabled: boolean
}

export function DemoScenarioChooser({ activeProfile, disabled }: DemoScenarioChooserProps) {
  const options = [...DEMO_SCENARIOS, { profile: "demo-user", label: "恢复默认演示" }]

  return (
    <Sheet>
      <SheetTrigger asChild>
        <Button type="button" variant="ghost" size="sm" className="px-2 text-primary" disabled={disabled}>
          场景演示
        </Button>
      </SheetTrigger>
      <SheetContent>
        <SheetHeader className="safe-top border-b border-border py-4 pl-5 pr-16">
          <SheetTitle>场景演示</SheetTitle>
          <SheetDescription>每个演示身份都有独立的会话记录。</SheetDescription>
        </SheetHeader>
        <nav aria-label="演示场景" className="chat-scroll flex-1 space-y-2 overflow-y-auto px-4 py-4">
          {options.map(({ profile, label }) => (
            <a
              key={profile}
              href={profileUrl(profile)}
              aria-current={activeProfile === profile || undefined}
              className="flex min-h-11 items-center rounded-xl border border-border px-3 text-sm font-medium hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary aria-[current=true]:border-primary aria-[current=true]:bg-[#eaf4ff] aria-[current=true]:text-primary"
            >
              {label}
            </a>
          ))}
        </nav>
      </SheetContent>
    </Sheet>
  )
}

function profileUrl(profile: string) {
  const url = new URL(window.location.href)
  url.searchParams.set("demo_profile", profile)
  return `${url.pathname}${url.search}${url.hash}`
}
