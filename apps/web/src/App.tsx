import { ChatScreen } from "@/components/chat/ChatScreen"
import { ModelTestScreen } from "@/components/dev/ModelTestScreen"

export default function App() {
  if (import.meta.env.DEV && /^\/model-test\/?$/.test(window.location.pathname)) {
    return <ModelTestScreen />
  }
  return <ChatScreen />
}
