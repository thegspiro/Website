import { useEffect, useState } from 'react';
import { api, ApiError, type DepartmentInfo } from '../api';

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
      <section className="card" aria-labelledby="details">
        <h2 id="details" className="mb-3 text-xl font-semibold">
          Details
        </h2>
        <dl className="grid grid-cols-[minmax(8rem,12rem)_1fr] gap-x-4 gap-y-2">
          <dt className="font-semibold">Type</dt>
          <dd>{DEPARTMENT_TYPES[dept.department_type] ?? dept.department_type}</dd>
          <dt className="font-semibold">Location</dt>
          <dd>{dept.location || '—'}</dd>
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
    </div>
  );
}
