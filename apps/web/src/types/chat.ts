export type Scenario = "return" | "billing" | "nearby"

export type ProgressState = "pending" | "active" | "complete"

export interface ProgressStep {
  label: string
  state: ProgressState
}

export interface ActiveRentalCardData {
  kind: "rental"
  startedAt: string
  station?: string
  returnStation?: string
  orderId?: string
  review?: ClarificationCardData
  ticketId?: string
  fee: string
  status: string
  returnTip?: string
}

export interface BillingCardData {
  kind: "billing"
  orderId: string
  duration: string
  baseFee: string
  overtimeFee: string
  total: string
  review?: ClarificationCardData
  ticketId?: string
}

export interface StationCardData {
  kind: "stations"
  stations: Array<{
    name: string
    distance: string
    umbrellas: number
    docks: number
  }>
}

export interface InvestigationCardData {
  kind: "investigation"
  outcome: "review_available" | "resolved" | "evidence_missing" | "review_submitted"
  title: string
  facts: Array<{ label: string; value: string }>
  orderId?: string
  ticketId?: string
}

export interface MaintenanceReportCardData {
  kind: "maintenance_report"
  station?: string
  status: "suspected" | "unavailable" | "resolved" | "not_recorded"
}

export interface ClarificationOption {
  label: string
  reply: string
  detail?: string
}

export interface ClarificationCardData {
  kind: "clarification"
  ticketId?: string
  case: "billing_dispute" | "borrow_unavailable" | "return_pending" | "return_failure" | "nearby_station" | "ticket_progress" | "pickup_charge" | "duplicate_payment"
  candidateIds: string[]
  title?: string
  prompt?: string
  hint?: string
  options?: ClarificationOption[]
  alternative?: ClarificationOption
}

export type BusinessCardData = ActiveRentalCardData | BillingCardData | StationCardData | InvestigationCardData | ClarificationCardData | MaintenanceReportCardData

export interface ChatMessage {
  pausedTasks?: string[]
  canPause?: boolean
  id: string
  role: "user" | "assistant"
  content: string
  createdAt?: string
  streaming?: boolean
  progress?: ProgressStep[]
  card?: BusinessCardData
}

export interface Conversation {
  id: string
  title: string
  preview: string
  createdAt: string
  updatedAt: string
  messageCount: number
}

export interface StreamScript {
  scenario: Scenario
  progressLabels: [string, string, string]
  response: string
  card: BusinessCardData
}
