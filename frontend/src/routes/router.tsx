import { Suspense, lazy } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useParams } from 'react-router-dom';
import { AppShell } from '../layouts/AppShell';
import { Dashboard, EmployeeDashboard, EmployeeLeads, EmployeeReport, EmployeesPage, ImportPage, LeadDetail, Leads, Login, NotificationsPage, ReassignmentsPage, ReportHistory, Reports } from '../pages';

// Heavier, less frequently used pages load on demand.
const Analytics = lazy(() => import('../pages/analytics').then((m) => ({ default: m.Analytics })));
const CreateLead = lazy(() => import('../pages/createLead').then((m) => ({ default: m.CreateLead })));
const EmployeeDailyReport = lazy(() => import('../pages/dailyReport').then((m) => ({ default: m.EmployeeDailyReport })));
const QuotationTemplate = lazy(() => import('../pages/quotationTemplate').then((m) => ({ default: m.QuotationTemplate })));
const ProjectList = lazy(() => import('../pages/projectList').then((m) => ({ default: m.ProjectList })));

function Role({ children, roles }: { children: React.ReactElement; roles?: string[] }) {
  const token = localStorage.getItem('token');
  if (!token) return <Navigate to="/login" replace />;
  const r = localStorage.getItem('role') || 'EMPLOYEE';
  if (roles && !roles.includes(r)) return <Navigate to="/dashboard" replace />;
  return children;
}
function DashboardGate() {
  const r = localStorage.getItem('role') || 'EMPLOYEE';
  return r === 'EMPLOYEE' ? <EmployeeDashboard /> : <Dashboard />;
}
function Detail() {
  const { id } = useParams();
  if (!id) return <Navigate to="/leads" replace />;
  return <LeadDetail id={id} />;
}
function LoginGate() {
  const token = localStorage.getItem('token');
  if (token) return <Navigate to="/dashboard" replace />;
  return <Login />;
}
export function AppRoutes() {
  return (
    <BrowserRouter>
      <Suspense fallback={<div style={{ padding: 24 }}>Loading…</div>}>
      <Routes>
        <Route path="/login" element={<LoginGate />} />
        <Route element={<AppShell />}>
          <Route path="/dashboard" element={<Role roles={['ADMIN', 'EMPLOYEE']}><DashboardGate /></Role>} />
          <Route path="/leads" element={<Role><Leads /></Role>} />
          <Route path="/leads/:id" element={<Role><Detail /></Role>} />
          <Route path="/create-lead" element={<Role roles={['ADMIN']}><CreateLead /></Role>} />
          <Route path="/import" element={<Role roles={['ADMIN']}><ImportPage /></Role>} />
          <Route path="/projects" element={<Role roles={['ADMIN', 'EMPLOYEE']}><ProjectList /></Role>} />
          <Route path="/employees" element={<Role roles={['ADMIN']}><EmployeesPage /></Role>} />
          <Route path="/employee-leads" element={<Role roles={['ADMIN']}><EmployeeLeads /></Role>} />
          <Route path="/reassignments" element={<Role roles={['ADMIN']}><ReassignmentsPage /></Role>} />
          <Route path="/reports" element={<Role roles={['ADMIN']}><Reports /></Role>} />
          <Route path="/report-history" element={<Role roles={['ADMIN']}><ReportHistory /></Role>} />
          <Route path="/my-report" element={<Role roles={['EMPLOYEE']}><EmployeeReport /></Role>} />
          <Route path="/daily-report" element={<Role roles={['EMPLOYEE']}><EmployeeDailyReport /></Role>} />
          <Route path="/quotation-template" element={<Role roles={['EMPLOYEE']}><QuotationTemplate /></Role>} />
          <Route path="/analytics" element={<Role roles={['ADMIN']}><Analytics /></Role>} />
          <Route path="/notifications" element={<Role><NotificationsPage /></Role>} />
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Route>
      </Routes>
      </Suspense>
    </BrowserRouter>
  );
}
