export interface NavItem { href: string; label: string; blurb: string }

export const NAV: Array<{ group: string; items: NavItem[]; collapsed?: boolean }> = [
  {
    group: "Pass your evaluation",
    items: [
      { href: "/mission", label: "Desk", blurb: "Live risk of your account on one screen" },
      { href: "/copilot", label: "Breach risk", blurb: "Chance of hitting your loss limit before the reset" },
      { href: "/policy", label: "Risk policy", blurb: "How much to risk on the next trade, from where you stand" },
      { href: "/trade-replay", label: "Trade replay", blurb: "Your own trades at the size Pajoru would have advised" },
      { href: "/pass-map", label: "Pass map", blurb: "Win rate and payoff you need to pass" },
      { href: "/risk", label: "Account & rules", blurb: "Live account, trading history, rule simulator" },
      { href: "/card", label: "Trader card", blurb: "Your account on a card you can share" },
    ],
  },
  {
    group: "Before you trade",
    items: [{ href: "/bot-lab", label: "Bot tester", blurb: "Test a trading bot with real costs" }],
  },
];
