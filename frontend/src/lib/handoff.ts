/** Hand-off of a Bot Lab result to the Pass Map (same browser tab session only). */

export interface BotHandoff { label: string; r: number[]; tradesPerDay: number | null; holdHours: number | null; profile: string; size: number; riskPct: number }

export const BOT_HANDOFF_KEY = "pajoru.passmap.bot";

export function saveBot(b: BotHandoff): boolean {
  try {
    sessionStorage.setItem(BOT_HANDOFF_KEY, JSON.stringify(b));
    return true;
  } catch {
    return false;
  }
}

export function readBotRaw(): string | null {
  try {
    return sessionStorage.getItem(BOT_HANDOFF_KEY);
  } catch {
    return null;
  }
}

export function parseBot(raw: string | null): BotHandoff | null {
  if (!raw) return null;
  try {
    const b = JSON.parse(raw) as BotHandoff;
    return Array.isArray(b.r) ? b : null;
  } catch {
    return null;
  }
}
