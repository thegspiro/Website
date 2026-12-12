import { Link } from 'react-router';

export function NotFoundPage() {
  return (
    <div>
      <h1 className="mb-4 text-3xl font-bold">Page not found</h1>
      <p>
        <Link to="/tickets">Go to your tickets</Link>
      </p>
    </div>
  );
}
