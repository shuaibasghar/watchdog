import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { ToastProvider } from "@/components/ui/toast";
import { QueryProvider } from "@/providers/query-provider";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
});

const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "WatchDog",
  description: "WhatsApp-first monitoring and safe-action agent for your website",
};

// A few slow dots that drift up the page. Pure decoration: hidden from screen readers and switched off for people who
// ask for less motion (see globals.css).
const PARTICLES = [
  { left: "10%", delay: "0s", color: "var(--cyan)" },
  { left: "25%", delay: "2s", color: "var(--magenta)" },
  { left: "45%", delay: "4s", color: "var(--cyan)" },
  { left: "65%", delay: "1s", color: "var(--amber)" },
  { left: "80%", delay: "3s", color: "var(--cyan)" },
  { left: "90%", delay: "5s", color: "var(--magenta)" },
];

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // suppressHydrationWarning: browser extensions (dark mode, grammar checkers, translators)
    // add attributes to <html> and <body> before React loads, which React reports as a
    // mismatch. It only silences attribute differences on these two tags, not on children.
    <html
      lang="en"
      className={`${inter.variable} ${jetbrainsMono.variable} dark h-full antialiased`}
      suppressHydrationWarning
    >
      <body className="min-h-full flex flex-col" suppressHydrationWarning>
        <div aria-hidden>
          {PARTICLES.map((p) => (
            <span key={p.left} className="particle" style={{ left: p.left, animationDelay: p.delay, background: p.color }} />
          ))}
        </div>
        <div className="relative z-10 flex min-h-full flex-1 flex-col">
          <QueryProvider>
            <ToastProvider>{children}</ToastProvider>
          </QueryProvider>
        </div>
      </body>
    </html>
  );
}
