import { ImageResponse } from "next/og";
import { EDGE_LABEL, EDGE_TONE, money, pctText, ramp } from "@/lib/card";
import { loadCard } from "./load";

export const alt = "Pajoru Trader Card";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

const INK = "#e6edf7";
const INK2 = "#8ea0b8";
const INK3 = "#64748b";

function Fact({ label, value, tone = INK }: { label: string; value: string; tone?: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", width: 250 }}>
      <div style={{ fontSize: 16, letterSpacing: 2, color: INK2 }}>{label.toUpperCase()}</div>
      <div style={{ fontSize: 36, fontWeight: 700, color: tone, marginTop: 6 }}>{value}</div>
    </div>
  );
}

/** Social preview of a published card: the headline numbers and the Pass Map, drawn on the server. */
export default async function Image({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const p = await loadCard(id);
  const c = p?.card;
  const box = { width: "100%", height: "100%", display: "flex", background: "linear-gradient(135deg, #0b1629, #060b16)", color: INK, padding: 52 };
  if (!c) {
    return new ImageResponse(<div style={{ ...box, alignItems: "center", justifyContent: "center", fontSize: 44 }}>Pajoru · Trader Card</div>, size);
  }
  const sandbox = c.environment === "sandbox";
  const m = c.map;
  const frac = (v: number, lo: number, hi: number) => Math.min(1, Math.max(0, (v - lo) / (hi - lo)));
  return new ImageResponse(
    (
      <div style={{ ...box, flexDirection: "column" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ fontSize: 22, letterSpacing: 5, color: "#67e8f9" }}>PAJORU · TRADER CARD</div>
          <div style={{ display: "flex", fontSize: 18, letterSpacing: 2, padding: "8px 18px", borderRadius: 20, color: sandbox ? "#e5b13a" : "#3ecf8e", border: `2px solid ${sandbox ? "#e5b13a" : "#3ecf8e"}` }}>
            {sandbox ? "SANDBOX · SIMULATED BALANCE" : "LIVE ACCOUNT"}
          </div>
        </div>
        <div style={{ display: "flex", marginTop: 34, flexGrow: 1 }}>
          <div style={{ display: "flex", flexDirection: "column", width: 620 }}>
            <div style={{ fontSize: 18, letterSpacing: 3, color: INK2 }}>CHANCE OF PASSING THE EVALUATION</div>
            {c.odds ? <div style={{ fontSize: 150, fontWeight: 700, lineHeight: 1.05, color: INK }}>{pctText(c.odds.p_pass)}</div>
              : <div style={{ fontSize: 64, fontWeight: 700, lineHeight: 1.6, color: INK3 }}>Not enough trades yet</div>}
            <div style={{ fontSize: 22, color: INK2 }}>{c.odds ? `simulated from ${c.trades.count} real trades under the account's rules` : (c.odds_needs ?? "")}</div>
            <div style={{ display: "flex", alignItems: "center", marginTop: 26, fontSize: 24, color: EDGE_TONE[c.edge.code] }}>
              <div style={{ width: 14, height: 14, borderRadius: 7, background: EDGE_TONE[c.edge.code], marginRight: 12 }} />
              {EDGE_LABEL[c.edge.code]}
            </div>
            <div style={{ display: "flex", marginTop: 34 }}>
              <Fact label="Win rate" value={pctText(c.trades.win_rate)} />
              <Fact label="Net result" value={money(c.trades.net_pnl, true)} tone={c.trades.net_pnl >= 0 ? "#3ecf8e" : "#eb6263"} />
            </div>
          </div>
          {m ? (
            <div style={{ display: "flex", flexDirection: "column", marginLeft: 40 }}>
              <div style={{ fontSize: 16, letterSpacing: 2, color: INK2, marginBottom: 10 }}>PASS MAP · WHERE THIS TRADER STANDS</div>
              <div style={{ display: "flex", flexDirection: "column", position: "relative" }}>
                {[...m.p_pass].reverse().map((row, r) => (
                  <div key={r} style={{ display: "flex" }}>
                    {row.map((v, k) => <div key={k} style={{ width: 54, height: 25, margin: 1, borderRadius: 3, background: ramp(v) }} />)}
                  </div>
                ))}
                <div style={{
                  position: "absolute", width: 22, height: 22, borderRadius: 11, background: "#e24d8b", border: "3px solid #070d1a",
                  left: 1 + frac(m.point.payoff, m.payoffs[0], m.payoffs[m.payoffs.length - 1]) * (m.payoffs.length - 1) * 56 + 28 - 11,
                  top: 1 + (1 - frac(m.point.win_rate, m.win_rates[0], m.win_rates[m.win_rates.length - 1])) * (m.win_rates.length - 1) * 27 + 13.5 - 11,
                }} />
              </div>
              <div style={{ fontSize: 15, color: INK3, marginTop: 8 }}>win rate ↑ · payoff → · bright = more likely to pass</div>
            </div>
          ) : null}
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: 16, color: INK3 }}>
          <div>{`Read-only from the MyFundedPerps API · SHA-256 ${c.fingerprint.sha256.slice(0, 12)}…`}</div>
          <div>Simulated odds. Not investment advice.</div>
        </div>
      </div>
    ),
    size,
  );
}
