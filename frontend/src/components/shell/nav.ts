export interface NavItem { href: string; label: string; code: string; blurb: string }

export const NAV: Array<{ group: string; items: NavItem[] }> = [
  {
    group: "Intelligence",
    items: [
      { href: "/dna", label: "Market DNA", code: "01", blurb: "Volatility, regimes, anomalies, correlation, fingerprints" },
      { href: "/twin", label: "Market Twin", code: "02", blurb: "3-D correlation network through time" },
      { href: "/time-machine", label: "Time Machine", code: "03", blurb: "Point-in-time replay without look-ahead" },
      { href: "/butterfly", label: "Butterfly Engine", code: "04", blurb: "Monte Carlo scenarios and sensitivity" },
    ],
  },
  {
    group: "Research",
    items: [
      { href: "/investigator", label: "AI Investigator", code: "05", blurb: "Eight agents, evidence-locked reports" },
      { href: "/events", label: "Event Intelligence", code: "07", blurb: "Documented events and event studies" },
      { href: "/quant", label: "Quant Laboratory", code: "08", blurb: "Walk-forward, Deflated Sharpe, PBO" },
      { href: "/bot-lab", label: "Bot Lab", code: "08b", blurb: "Test trading bots with real prop-firm costs" },
      { href: "/memory", label: "Market Memory", code: "09", blurb: "Searchable research and hypotheses" },
    ],
  },
  {
    group: "Risk",
    items: [
      { href: "/risk", label: "Risk Intelligence", code: "06", blurb: "Prop-firm rules, simulator, VaR/ES" },
      { href: "/pass-map", label: "Pass Map", code: "06b", blurb: "Heatmap of your odds of passing an evaluation" },
      { href: "/card", label: "Trader Card", code: "06c", blurb: "Your account on one shareable card" },
      { href: "/copilot", label: "Risk Copilot", code: "06d", blurb: "Live chance of breaching before the reset" },
      { href: "/mission", label: "Mission Control", code: "06e", blurb: "Every live risk number on one screen" },
    ],
  },
  {
    group: "Ecosystem",
    items: [
      { href: "/network", label: "Research Network", code: "12", blurb: "Publications, reproducibility, quality ranking" },
      { href: "/developers", label: "API & SDK", code: "10", blurb: "Keys, endpoints, SDKs" },
      { href: "/control", label: "Control Center", code: "11", blurb: "Status, data, models, jobs, audit" },
    ],
  },
];
