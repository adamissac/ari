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

afterEach(() => vi.unstubAllGlobals());

it.each([[403, 'project owner'], [404, 'unavailable for this project'], [503, 'Try again']] as const)(
  'checks owner access without granting consent and recovers from %i', async (code, message) => {
    const send = vi.fn()
      .mockResolvedValueOnce(new Response(null, { status: code }))
      .mockResolvedValueOnce(new Response(null, { headers: { 'content-type': 'text/html; charset=utf-8' } }));
    vi.stubGlobal('fetch', send);
    render(<LiveCheckPage />);
    expect(send).not.toHaveBeenCalled();
    const button = screen.getByRole('button', { name: 'Check Supabase access' });
    fireEvent.click(button);
    await screen.findByText(new RegExp(message));
    expect(screen.queryByText('Manage Supabase connection')).toBeNull();
    fireEvent.click(button);
    expect((await screen.findByText('Manage Supabase connection')).getAttribute('href')).toBe('/api/v1/projects/p1/supabase');
    expect(send).toHaveBeenCalledWith('/api/v1/projects/p1/supabase', expect.objectContaining({ cache: 'no-store', redirect: 'error' }));
  },
);
