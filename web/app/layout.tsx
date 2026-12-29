import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { PwaLifecycle } from "@/components/pwa/pwa-lifecycle";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-sans" });
const jetbrainsMono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-mono" });

export const viewport: Viewport = {
  themeColor: "#05070a",
  width: "device-width",
  initialScale: 1,
};

export const metadata: Metadata = {
  title: "ASTERIA — Institutional Crypto Futures & Whale Terminal",
  description:
    "Terminal riset derivatif kripto, radar whale on-chain, AI trading desk, dan simulator paper trading deterministik.",
  manifest: "/manifest.webmanifest",
  appleWebApp: {
    capable: true,
    title: "Asteria",
    statusBarStyle: "black-translucent",
  },
  icons: {
    icon: [
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: [{ url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" }],
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="id" className={`dark ${inter.variable} ${jetbrainsMono.variable}`}>
      <body className="min-h-screen bg-[#05070a] text-[#e6edf3] font-sans antialiased selection:bg-amber-500/30 selection:text-amber-200">
        <PwaLifecycle />
        {children}
      </body>
    </html>
  );
}
