import source from '../../backend/app/static/js/help-find.js?raw';

// The help pages' search is a plain script the API serves with /help. It is
// tested here because this is where the repository runs JavaScript tests.
interface Entry {
  t: string;
  u: string;
  a: string;
  k: string;
  y?: string;
  q?: string;
  s?: number;
  c?: number;
}
interface Result {
  found: Entry[];
  unknownCode: string;
  corrected: string[];
  close: boolean;
}
interface Find {
  prepare: (entries: Entry[]) => unknown;
  search: (index: unknown, query: string, limit?: number) => Result;
  note: (result: Result) => string;
  items: (result: Result, base: string) => HTMLElement[];
}

const entry = (t: string, y: string | undefined, a: string, k = '', more: Partial<Entry> = {}): Entry => ({
  t,
  u: `${t.toLowerCase().replace(/[^a-z0-9]+/g, '-')}/`,
  a,
  k,
  ...(y ? { y } : {}),
  ...more,
});

const ENTRIES = [
  entry('Swap a shift', undefined, 'Shifts', 'my shifts choose', { s: 3, c: 1 }),
  entry('Do an equipment check', undefined, 'Shifts', 'truck apparatus checklist', { s: 5 }),
  entry('Log apparatus maintenance', undefined, 'Apparatus', 'repair service vehicle'),
  entry('Ask for time off', undefined, 'Shifts', 'vacation dates'),
  entry('Record a dues payment', undefined, 'Finance', 'money member'),
  entry('Generated shifts do not appear on the calendar', 'problem', 'Shifts', 'pattern dates'),
  entry('Shift swap: request denied unexpectedly', 'problem', 'Shifts', 'officer approve'),
  entry('You were signed out after a period of inactivity', 'problem', 'Signing in', 'session timeout'),
  entry('Incorrect username or password', 'problem', 'Signing in', 'spelling account', {
    q: 'I cannot sign in | forgot my password',
  }),
  entry('Insufficient stock: 2 available, 5 requested', 'problem', 'Inventory', 'shelf count issue'),
  entry('Page shows blank or "Loading chunk failed"', 'problem', 'Server', 'reload cache'),
  entry('An upload larger than 1 MB fails with 413', 'problem', 'Server', 'nginx entity large'),
  entry('LB-AUTH-001: Not signed in', 'code', 'Error codes', 'cookie'),
  entry('LB-AUTH-002: Session expired or invalid', 'code', 'Error codes', 'token', {
    q: 'Could not validate credentials',
  }),
  entry('LB-SYS-001: Unhandled server error', 'code', 'Error codes', 'log', { q: 'Internal server error' }),
  entry('LB-API-404: Record not found', 'code', 'Error codes', 'deleted'),
  entry('Shifts', 'subject', 'Use the app'),
  entry('Scheduling settings', 'guide', 'Shifts', 'rules seats'),
];

describe('help search', () => {
  // The script leaves its functions on the window it is given.
  const scope: { LbFind?: Find } = {};
  new Function('window', 'document', source)(scope, document);
  const find = scope.LbFind as Find;
  const index = find.prepare(ENTRIES);
  const first = (query: string) => find.search(index, query).found[0]?.t;

  it.each([
    'LB-AUTH-002',
    'lb auth 2',
    'auth-002',
    'LB-AUTH-0O2',
    'Could not validate credentials (Error code: LB-AUTH-002)',
    'Could not validate credentials',
  ])('finds the error code in %j', (query) => {
    expect(first(query)).toBe('LB-AUTH-002: Session expired or invalid');
  });

  it('lists the codes that begin the way one does', () => {
    const { found, unknownCode } = find.search(index, 'LB-AUTH');
    expect(found.map((e) => e.t.slice(0, 11))).toEqual(['LB-AUTH-001', 'LB-AUTH-002']);
    expect(unknownCode).toBe('');
  });

  it('says so when a code has no page, and offers the nearest', () => {
    const result = find.search(index, 'LB-AUTH-099');
    expect(find.note(result)).toBe('There is no page for LB-AUTH-099. Codes like it:');
    expect(result.found).toHaveLength(2);
  });

  it('knows a web status from other numbers', () => {
    expect(first('error 404')).toBe('LB-API-404: Record not found');
    expect(first('413')).toBe('An upload larger than 1 MB fails with 413');
  });

  it.each([
    ['trade a shift', 'Swap a shift'],
    ['truck check', 'Do an equipment check'],
    ['broken rig', 'Log apparatus maintenance'],
    ['vacation', 'Ask for time off'],
    ['kicked out', 'You were signed out after a period of inactivity'],
    ['cant log in', 'Incorrect username or password'],
    ['white screen', 'Page shows blank or "Loading chunk failed"'],
    ['pay dues', 'Record a dues payment'],
  ])('understands %j', (query, title) => {
    expect(first(query)).toBe(title);
  });

  it('finds a pasted message whatever its numbers are', () => {
    expect(first('Insufficient stock: 1 available, 9 requested')).toBe('Insufficient stock: 2 available, 5 requested');
    expect(first('Internal server error, reference 3f2a9c1e44aa0b12')).toBe('LB-SYS-001: Unhandled server error');
  });

  it('puts right a misspelling and says it did', () => {
    const result = find.search(index, 'calender not showing shfits');
    expect(result.found[0]?.t).toBe('Generated shifts do not appear on the calendar');
    expect(find.note(result)).toBe('Showing results for “calendar shift”');
  });

  it('finds words that are not finished yet', () => {
    expect(first('equipm')).toBe('Do an equipment check');
  });

  it('says when nothing matches', () => {
    const result = find.search(index, 'zzzzqqq');
    expect(result.found).toEqual([]);
    expect(find.note(result)).toContain('Nothing matches');
    expect(find.search(index, '???').found).toEqual([]);
  });

  it('shows titles as text and links under the help address', () => {
    const odd = find.prepare([entry('<img src=x onerror=alert(1)> photo', 'problem', 'Members')]);
    const [row] = find.items(find.search(odd, 'photo'), '../..');
    const link = row?.querySelector('a');
    expect(link?.getAttribute('href')).toBe('../../-img-src-x-onerror-alert-1-photo/');
    expect(row?.querySelector('img')).toBeNull();
    expect(row?.textContent).toContain('Problem, Members');
  });
});
