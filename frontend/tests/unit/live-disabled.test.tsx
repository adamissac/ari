import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import LiveCheckPage from '@/app/(console)/projects/[projectId]/live/page';

const state = vi.hoisted(() => ({ repo: '', reload: vi.fn() }));
vi.mock('@/components/project', () => ({
  useProject: () => ({ project: { id: 'p1' }, selectedRepo: state.repo ? { id: state.repo } : null }),
}));
vi.mock('@/lib/use-resource', () => ({
  useResource: () => ({ status: 'ready', data: { enabled: false }, reload: state.reload }),
}));
afterEach(cleanup);

it('keeps repository findings separate from unavailable live results', () => {
  state.repo = 'app/1';
  render(<LiveCheckPage />);
  expect(screen.getByRole('link').getAttribute('href')).toBe('/projects/p1/findings?repo=app%2F1');
  expect(screen.queryByTestId('live-run')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh availability' }));
  expect(state.reload).toHaveBeenCalledOnce();
});

it('offers setup when no repository is selected', () => {
  state.repo = '';
  render(<LiveCheckPage />);
  expect(screen.getByRole('link').getAttribute('href')).toBe('/projects/p1/settings#connect-repo');
});
