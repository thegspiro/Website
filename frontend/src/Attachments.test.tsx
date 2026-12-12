import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { bodyOf, ME, mockApi, renderApp } from './test/helpers';

afterEach(() => vi.unstubAllGlobals());

function png(name: string, size = 100) {
  return new File([new Uint8Array(size)], name, { type: 'image/png' });
}

function detail(attachments: { id: number; filename: string; size: number }[] = []) {
  return {
    ticket: {
      id: 9,
      subject: 'Printer',
      status: 'new',
      created_at: '2026-12-12T10:00:00Z',
      last_activity_at: '2026-12-12T10:00:00Z',
    },
    messages: [
      {
        id: 21,
        author_type: 'customer',
        author_name: 'Dana Ruiz',
        body: 'It is jammed',
        created_at: '2026-12-12T10:00:00Z',
        attachments,
      },
    ],
  };
}

describe('ticket attachments', () => {
  it('sends chosen files one by one after the ticket is created', async () => {
    // applyAccept off so the .exe reaches the portal's own check.
    const user = userEvent.setup({ applyAccept: false });
    const calls = mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets' && init.method === 'POST')
        return { status: 201, body: { id: 9, message_id: 21 } };
      if (url === '/api/portal/tickets/9/messages/21/attachments')
        return { status: 201, body: { id: 1, filename: 'x', size: 1 } };
      if (url === '/api/portal/tickets/9')
        return { status: 200, body: detail([{ id: 1, filename: 'jam.png', size: 2048 }]) };
      return undefined;
    });

    renderApp('/tickets/new');
    await user.type(await screen.findByLabelText('Subject'), 'Printer');
    await user.type(screen.getByLabelText('What do you need help with?'), 'It is jammed');
    const input = screen.getByLabelText(/Attach files/);
    await user.upload(input, [png('jam.png'), png('tray.png'), new File(['MZ'], 'tool.exe')]);
    expect(screen.getByRole('alert')).toHaveTextContent('tool.exe: this type of file can’t be attached.');
    const chosen = screen.getByRole('list', { name: 'Files to send' });
    expect(within(chosen).getAllByRole('listitem')).toHaveLength(2);
    await user.click(screen.getByRole('button', { name: 'Remove tray.png' }));

    await user.click(screen.getByRole('button', { name: 'Send' }));
    const files = await screen.findByRole('list', { name: 'Attached files' });
    const link = within(files).getByRole('link', { name: 'jam.png' });
    expect(link).toHaveAttribute('href', '/api/portal/attachments/1');
    expect(within(files).getByText('2 KB')).toBeInTheDocument();

    const created = calls.find((c) => c.url === '/api/portal/tickets' && c.init.method === 'POST')!;
    expect(bodyOf(created.init)).toEqual({ subject: 'Printer', body: 'It is jammed' });
    const uploads = calls.filter((c) => c.url.endsWith('/attachments'));
    expect(uploads).toHaveLength(1);
    const [upload] = uploads;
    const form = upload!.init.body as FormData;
    expect((form.get('file') as File).name).toBe('jam.png');
    const headers = upload!.init.headers as Record<string, string>;
    expect(headers['X-CSRF-Token']).toBe('csrf-123');
    expect(headers['X-Requested-With']).toBe('logbook-portal');
    expect(headers['Content-Type']).toBeUndefined();
  });

  it('says which files did not attach to a reply', async () => {
    const user = userEvent.setup();
    mockApi((url, init) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      if (url === '/api/portal/tickets/9/messages' && init.method === 'POST')
        return { status: 201, body: { id: 22, status: 'waiting_on_us' } };
      if (url === '/api/portal/tickets/9/messages/22/attachments')
        return { status: 422, body: { detail: "scan.pdf: the file's contents don't match its type." } };
      if (url === '/api/portal/tickets/9') return { status: 200, body: detail() };
      return undefined;
    });

    renderApp('/tickets/9');
    await user.type(await screen.findByLabelText('Add a reply'), 'Here it is');
    await user.upload(
      screen.getByLabelText(/Attach files/),
      new File(['%PDF-'], 'scan.pdf', { type: 'application/pdf' })
    );
    await user.click(screen.getByRole('button', { name: 'Send reply' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Your message was sent, but these files were not attached');
    expect(alert).toHaveTextContent("scan.pdf: the file's contents don't match its type.");
  });

  it('refuses files over 10 MB and more than five', async () => {
    const user = userEvent.setup();
    mockApi((url) => {
      if (url === '/api/portal/me') return { status: 200, body: ME };
      return undefined;
    });
    renderApp('/tickets/new');
    const input = await screen.findByLabelText(/Attach files/);
    await user.upload(input, [
      png('huge.png', 10 * 1024 * 1024 + 1),
      ...[1, 2, 3, 4, 5, 6].map((n) => png(`${n}.png`)),
    ]);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('huge.png: files can be up to 10 MB.');
    expect(alert).toHaveTextContent('6.png: a message can have up to 5 files.');
    expect(input).toBeDisabled();
  });
});
