import type { Metadata } from 'next';
import type { ReactNode } from 'react';

// Shared reports are private to whoever holds the link: never indexed, never sent as a referrer.
export const metadata: Metadata = {
  title: 'Security report · Ari',
  robots: { index: false, follow: false, nocache: true, googleBot: { index: false, follow: false } },
  referrer: 'no-referrer',
};

export default function ReportLayout({ children }: { children: ReactNode }) {
  return children;
}
