import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { Scenery } from "@/components/layout/scenery";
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

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    // suppressHydrationWarning: browser extensions (dark mode, grammar checkers, translators)
    // add attributes to <html> and <body> before React loads, which React reports as a
    // mismatch. It only silences attribute differences on these two tags, not on children.
    <html
      lang="en"
      className={`${inter.variable} ${jetbrainsMono.variable} h-full antialiased`}
      suppressHydrationWarning
    >
      <body className="min-h-full flex flex-col" suppressHydrationWarning>
        <Scenery />
        <div className="relative z-10 flex min-h-full flex-1 flex-col">
          <QueryProvider>
            <ToastProvider>{children}</ToastProvider>
          </QueryProvider>
        </div>
      </body>
    </html>
  );
}
