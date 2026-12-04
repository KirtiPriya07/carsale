import type { Metadata, Viewport } from "next";
import { Tinos } from "next/font/google";

import "./globals.css";
import { Providers } from "./providers";

// Metric-compatible with Times New Roman, for devices that do not ship it.
const tinos = Tinos({
  variable: "--font-tinos",
  subsets: ["latin"],
  weight: ["400", "700"],
  style: ["normal", "italic"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "Ava Motors · Find your next car by talking to it",
  description:
    "Browse quality used cars the normal way, or just talk. Ava, our AI car specialist, searches, compares and shows you cars while you chat.",
};

export const viewport: Viewport = {
  themeColor: "#f4f1ea",
  width: "device-width",
  initialScale: 1,
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en-GB" className={tinos.variable}>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
