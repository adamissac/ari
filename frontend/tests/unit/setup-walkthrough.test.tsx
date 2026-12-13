import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { SetupDone } from '@/components/onboarding/setup-done';

afterEach(cleanup);

it('links to the four project areas with the selected repository and has no coach dialog', () => {
  render(<SetupDone projectId="prj_12345678" repoId="rep_12345678" onBack={vi.fn()} />);

  const links = [
    ['Overview', '/projects/prj_12345678?repo=rep_12345678'],
    ['Problems', '/projects/prj_12345678/findings?repo=rep_12345678'],
    ['Live check', '/projects/prj_12345678/live?repo=rep_12345678'],
    ['Settings', '/projects/prj_12345678/settings?repo=rep_12345678'],
  ];
  for (const [label, href] of links) {
    expect(screen.getByRole('link', { name: label }).getAttribute('href')).toBe(href);
  }

  expect(screen.getByTestId('setup-done').querySelector('[data-testid="coach-spotlight"]')).toBeNull();
  expect(screen.queryByRole('dialog')).toBeNull();
});
