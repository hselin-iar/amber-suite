import type { Metadata } from "next";
import { GeistMono } from "geist/font/mono";
import { GeistSans } from "geist/font/sans";
import { Suspense } from "react";
import "./globals.css";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AppHeader } from "./AppHeader";
import { AppSidebar } from "./AppSidebar";
import { CommandMenu } from "./CommandMenu";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "Amber",
  description: "Ask the Amber specialists about a bid package and see what they did",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`dark ${GeistSans.variable} ${GeistMono.variable}`}>
      <body>
        <Providers>
          <TooltipProvider delayDuration={300}>
            <SidebarProvider>
              <Suspense fallback={null}>
                <AppSidebar />
              </Suspense>
              <SidebarInset className="min-w-0">
                <AppHeader />
                {children}
              </SidebarInset>
            </SidebarProvider>
            <CommandMenu />
          </TooltipProvider>
        </Providers>
      </body>
    </html>
  );
}
