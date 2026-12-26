import { Route, Routes } from 'react-router';
import { Layout } from './Layout';
import { RequireAuth } from './RequireAuth';
import { AccountPage } from './pages/AccountPage';
import { DepartmentPage } from './pages/DepartmentPage';
import { HomePage } from './pages/HomePage';
import { InvitePage } from './pages/InvitePage';
import { NewTicketPage } from './pages/NewTicketPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { QuotePage } from './pages/QuotePage';
import { QuotesPage } from './pages/QuotesPage';
import { SignInPage } from './pages/SignInPage';
import { TicketPage } from './pages/TicketPage';
import { TicketsPage } from './pages/TicketsPage';

export function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route
          index
          element={
            <RequireAuth>
              <HomePage />
            </RequireAuth>
          }
        />
        <Route path="sign-in" element={<SignInPage />} />
        <Route path="invite" element={<InvitePage />} />
        <Route
          path="tickets"
          element={
            <RequireAuth>
              <TicketsPage />
            </RequireAuth>
          }
        />
        <Route
          path="tickets/new"
          element={
            <RequireAuth>
              <NewTicketPage />
            </RequireAuth>
          }
        />
        <Route
          path="tickets/:ticketId"
          element={
            <RequireAuth>
              <TicketPage />
            </RequireAuth>
          }
        />
        <Route
          path="quotes"
          element={
            <RequireAuth>
              <QuotesPage />
            </RequireAuth>
          }
        />
        <Route
          path="quotes/:quoteId"
          element={
            <RequireAuth>
              <QuotePage />
            </RequireAuth>
          }
        />
        <Route
          path="department"
          element={
            <RequireAuth>
              <DepartmentPage />
            </RequireAuth>
          }
        />
        <Route
          path="account"
          element={
            <RequireAuth>
              <AccountPage />
            </RequireAuth>
          }
        />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
