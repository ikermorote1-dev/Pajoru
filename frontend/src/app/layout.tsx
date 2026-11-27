import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./globals.css";
import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Shell } from "@/components/shell/Shell";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: { default: "NEXUS Ω — Financial Intelligence Engine", template: "%s · NEXUS Ω" },
  description: "Open-source research platform for perpetual-futures markets: market DNA, point-in-time replay, scenario simulation, evidence-locked AI investigation and prop-firm risk intelligence.",
};

export const viewport: Viewport = { themeColor: "#060b16", width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Providers>
          <Shell>{children}</Shell>
        </Providers>
      </body>
    </html>
  );
}
