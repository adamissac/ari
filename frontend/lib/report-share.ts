import type { MeResponse, Project, PublicReport } from '@hackatl/frontend-transport';

/** Where a shared report lives. The token is the whole secret, so it is the only path part. */
export function reportUrl(origin: string, token: string): string {
  return `${origin.replace(/\/$/, '')}/report/${encodeURIComponent(token)}`;
}

/** Only owners make, see or turn off links (the backend enforces it; this only hides the control). */
export function isProjectOwner(me: MeResponse, project: Pick<Project, 'org_id'>): boolean {
  return me.memberships.some(m => m.organization.id === project.org_id && m.role === 'owner');
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** "Checked by Ari: 0 open problems, 3 proven fixed." */
export function reportHeadline(report: Pick<PublicReport, 'open' | 'fixed'>): string {
  return `Checked by Ari: ${plural(report.open, 'open problem', 'open problems')}, ${report.fixed} proven fixed.`;
}

/** One plain sentence under the headline, true for the numbers it describes. */
export function reportVerdict(report: Pick<PublicReport, 'open' | 'fixed' | 'last_checked_at'>): string {
  if (report.last_checked_at === null) return 'Ari has not finished a check of this app yet.';
  if (report.open === 0 && report.fixed === 0) return 'Ari checked this app the way a stranger would and found nothing they could reach.';
  if (report.open === 0) return 'Everything Ari found has been fixed, and a fresh check proved it.';
  return `Ari found ${plural(report.open, 'thing', 'things')} a stranger could still reach. The owner can see the details and fix each one.`;
}
