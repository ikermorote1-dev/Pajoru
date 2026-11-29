export interface NavItem { href: string; label: string; blurb: string }

export const NAV: Array<{ group: string; items: NavItem[] }> = [
  {
    group: "Your account",
    items: [
      { href: "/mission", label: "Desk", blurb: "Live risk of your account on one screen" },
      { href: "/copilot", label: "Breach risk", blurb: "Chance of hitting your loss limit before the reset" },
      { href: "/policy", label: "Risk policy", blurb: "How much to risk on the next trade, from where you stand" },
      { href: "/risk", label: "Account & rules", blurb: "Live account, trading history, rule simulator" },
      { href: "/pass-map", label: "Pass map", blurb: "Win rate and payoff you need to pass" },
      { href: "/card", label: "Trader card", blurb: "Your account on a card you can share" },
    ],
  },
  {
    group: "Strategies",
    items: [
      { href: "/bot-lab", label: "Bot tester", blurb: "Test a trading bot with real costs" },
      { href: "/quant", label: "Backtests", blurb: "Walk-forward tests that account for overfitting" },
    ],
  },
  {
    group: "Markets",
    items: [
      { href: "/dna", label: "Volatility & regimes", blurb: "How a market behaves, measured" },
      { href: "/twin", label: "Correlations", blurb: "How markets move together over time" },
      { href: "/time-machine", label: "Replay", blurb: "Step through history without seeing ahead" },
      { href: "/butterfly", label: "Scenarios", blurb: "Simulated paths for a market" },
      { href: "/events", label: "Events", blurb: "Market moves around dated events" },
      { href: "/investigator", label: "Investigator", blurb: "Questions answered from the data" },
    ],
  },
  {
    group: "Workspace",
    items: [
      { href: "/memory", label: "Notes", blurb: "Saved results and hypotheses" },
      { href: "/network", label: "Shared research", blurb: "Results others can re-run" },
      { href: "/developers", label: "API", blurb: "Keys, endpoints and SDKs" },
      { href: "/control", label: "System status", blurb: "Data, jobs and health" },
    ],
  },
];
