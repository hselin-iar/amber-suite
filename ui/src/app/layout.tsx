import type { Metadata } from "next";
import "./globals.css";
import "@/components/components.css";
import "@/components/intel.css";
import "@/components/ask/ask.css";
import { Providers } from "./providers";
import { Rail } from "./Rail";
import { CommandMenu } from "./CommandMenu";

export const metadata: Metadata = {
  title: "Amber console",
  description: "Operator console for the Amber Specialist Suite",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Providers>
          <div className="shell">
            <Rail />
            {children}
          </div>
          <CommandMenu />
        </Providers>
      </body>
    </html>
  );
}
