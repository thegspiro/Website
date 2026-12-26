import { useEffect, useState } from 'react';
import { api, ApiError, type DepartmentInfo } from '../api';
import { DepartmentExport } from '../DepartmentExport';

const DEPARTMENT_TYPES: Record<string, string> = {
  volunteer: 'Volunteer',
  combination: 'Combination',
  career: 'Career',
  other: 'Other',
};

const HOSTING: Record<string, string> = {
  not_installed: 'Not installed yet',
  unraid: 'Unraid',
  docker: 'Docker on Linux',
  cloud: 'Cloud server',
  other: 'Other',
  unsure: 'Not sure',
};

/** Minutes as hours for people: 90 -> "1.5 h". Matches the admin pages. */
export function hoursText(minutes: number): string {
  return `${String(Number((minutes / 60).toFixed(2)))} h`;
}

function PlanCard({ plan }: { plan: DepartmentInfo['plan'] }) {
  const { minutes_bought: bought, minutes_used: used } = plan;
  const left = Math.max(bought - used, 0);
  const percent = bought > 0 ? Math.min(100, Math.round((used * 100) / bought)) : 0;
  const tone = bought - used < 0 ? 'fill-red-800' : left * 5 < bought ? 'fill-amber-700' : 'fill-green-700';
  return (
    <section className="card" aria-labelledby="plan">
      <h2 id="plan" className="mb-3 text-xl font-semibold">
        Your support
      </h2>
      <div className="grid gap-6 sm:grid-cols-2">
        <dl className="grid grid-cols-[minmax(6rem,8rem)_1fr] content-start gap-x-4 gap-y-2">
          <dt className="font-semibold">Plan</dt>
          <dd>{plan.name || 'None on file'}</dd>
          <dt className="font-semibold">Renews</dt>
          <dd>{plan.renews_on ?? 'No date set'}</dd>
        </dl>
        {bought > 0 ? (
          <div>
            <p className="text-3xl font-extrabold">{hoursText(left)} left</p>
            {/* SVG geometry, not a style attribute: the portal's CSP allows no inline styles. */}
            <svg
              className="my-2 block h-3 w-full"
              viewBox="0 0 100 10"
              preserveAspectRatio="none"
              role="img"
              aria-label={`${hoursText(used)} used of ${hoursText(bought)}`}
            >
              <rect className="fill-slate-200 dark:fill-slate-700" width="100" height="10" rx="2" />
              {percent > 0 && <rect className={tone} width={percent} height="10" rx="2" />}
            </svg>
            <p className="hint">
              {hoursText(used)} used of {hoursText(bought)} of support time
            </p>
          </div>
        ) : (
          <p className="hint">No prepaid support hours. You can ask us for a quote any time.</p>
        )}
      </div>
    </section>
  );
}

export function DepartmentPage() {
  const [data, setData] = useState<DepartmentInfo | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    api<DepartmentInfo>('/department')
      .then((result) => {
        if (active) setData(result);
      })
      .catch((err: unknown) => {
        if (active) setError(err instanceof ApiError ? err.message : 'Could not load your department.');
      });
    return () => {
      active = false;
    };
  }, []);

  if (error)
    return (
      <div className="alert" role="alert">
        {error}
      </div>
    );
  if (!data) return <p role="status">Loading…</p>;
  const dept = data.department;

  return (
    <div className="max-w-3xl space-y-8">
      <h1 className="text-3xl font-bold">{dept.name}</h1>
      <PlanCard plan={data.plan} />
      <section className="card" aria-labelledby="details">
        <h2 id="details" className="mb-3 text-xl font-semibold">
          Details
        </h2>
        <dl className="grid grid-cols-[minmax(8rem,12rem)_1fr] gap-x-4 gap-y-2">
          <dt className="font-semibold">Type</dt>
          <dd>{DEPARTMENT_TYPES[dept.department_type] ?? dept.department_type}</dd>
          <dt className="font-semibold">Location</dt>
          <dd>{dept.location || 'Not on file'}</dd>
          <dt className="font-semibold">The Logbook runs on</dt>
          <dd>{HOSTING[dept.hosting] ?? dept.hosting}</dd>
        </dl>
      </section>
      <section aria-labelledby="contacts">
        <h2 id="contacts" className="mb-3 text-xl font-semibold">
          Contacts
        </h2>
        <ul className="grid gap-4 sm:grid-cols-2">
          {data.contacts.map((contact) => (
            <li key={contact.id} className="card">
              <p className="font-semibold">
                {contact.name}
                {contact.is_primary && <span className="hint font-normal"> · primary contact</span>}
              </p>
              {contact.role && <p>{contact.role}</p>}
              <p className="break-all">{contact.email}</p>
              {contact.phone && <p>{contact.phone}</p>}
            </li>
          ))}
        </ul>
        <p className="hint mt-4">
          To change these details or add a contact, open a ticket or <a href="/contact">contact support</a>.
        </p>
      </section>
      <DepartmentExport />
    </div>
  );
}
