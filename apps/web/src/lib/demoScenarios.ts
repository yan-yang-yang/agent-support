export const DEMO_SCENARIOS = [
  {
    profile: "demo-return-fee-user",
    label: "已还伞仍计费",
    prompt: "伞已经还了，为什么还在计费？",
  },
  {
    profile: "demo-duplicate-payment-user",
    label: "订单重复扣费",
    prompt: "这笔订单怎么显示扣了两次？",
  },
  {
    profile: "demo-borrow-failure-user",
    label: "扫码借伞失败",
    prompt: "科技园 A 口显示有伞，为什么扫码借不出来？",
  },
] as const

export type DemoScenario = (typeof DEMO_SCENARIOS)[number]
