import type { Metadata } from 'next'
import { Outfit } from 'next/font/google'
import './globals.css'

const outfit = Outfit({ subsets: ['latin'] })

export const metadata: Metadata = {
  title: 'PlotFlicks Studio',
  description: 'Autonomous Content Generation System',
}

export default function RootLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <html lang="en" className="dark">
      <body className={`${outfit.className} bg-black text-slate-200 antialiased selection:bg-rose-500/30`}>{children}</body>
    </html>
  )
}
