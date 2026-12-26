import { useEffect, useState } from 'react';
import { Link, NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { api } from '../services/api';
import { EmployeeLoginPopup } from '../components/LoginPopup';
import { HourlyReminderPopup } from '../components/HourlyReminderPopup';

const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: '◧', roles: ['ADMIN', 'EMPLOYEE'] },
  { to: '/leads', label: 'Leads', icon: '☰', roles: ['ADMIN', 'EMPLOYEE'] },
  { to: '/create-lead', label: 'Create Lead', icon: '＋', roles: ['ADMIN'] },
  { to: '/my-report', label: 'Reports', icon: '▥', roles: ['EMPLOYEE'] },
  { to: '/daily-report', label: 'Daily Report', icon: '🗓', roles: ['EMPLOYEE'] },
  { to: '/quotation-template', label: 'Quotation Template', icon: '🧾', roles: ['EMPLOYEE'] },
  { to: '/import', label: 'Import', icon: '⤴', roles: ['ADMIN'] },
  { to: '/projects', label: 'Project List', icon: '📁', roles: ['ADMIN', 'EMPLOYEE'] },
  { to: '/employees', label: 'Employees', icon: '👤', roles: ['ADMIN'] },
  { to: '/employee-leads', label: 'Employee Leads', icon: '👥', roles: ['ADMIN'] },
  { to: '/reassignments', label: 'Reassign', icon: '⇄', roles: ['ADMIN'] },
  { to: '/reports', label: 'Reports', icon: '▥', roles: ['ADMIN'] },
  { to: '/report-history', label: 'Employee Report History', icon: '▦', roles: ['ADMIN'] },
  { to: '/analytics', label: 'Analytics', icon: '▤', roles: ['ADMIN'] },
  { to: '/notifications', label: 'Notifications', icon: '🔔', roles: ['ADMIN', 'EMPLOYEE'] },
];

export function AppShell() {
  const navigate = useNavigate();
  const location = useLocation();
  const role = localStorage.getItem('role') || 'EMPLOYEE';
  const [unread, setUnread] = useState(0);
  const [navOpen, setNavOpen] = useState(false);
  const [userName, setUserName] = useState(localStorage.getItem('user_name') || role);
  // The drawer is a mobile overlay: close it on navigation and on Escape.
  useEffect(() => { setNavOpen(false); }, [location.pathname]);
  useEffect(() => {
    if (!navOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setNavOpen(false); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [navOpen]);
  useEffect(() => {
    const loadUnread = () => {
      api.get('/notifications').then((r) => {
        const items = Array.isArray(r.data) ? r.data : [];
        setUnread(items.filter((n: any) => !n.is_read).length);
      }).catch(() => {});
    };
    loadUnread();
    const t = setInterval(loadUnread, 60000);
    const onRead = () => setUnread(0);
    const onDue = () => loadUnread();
    window.addEventListener('crm:notifications-read', onRead);
    window.addEventListener('crm:reminders-due', onDue);
    return () => {
      clearInterval(t);
      window.removeEventListener('crm:notifications-read', onRead);
      window.removeEventListener('crm:reminders-due', onDue);
    };
  }, []);
  useEffect(() => {
    if (localStorage.getItem('user_name')) return;
    api.get('/masters').then(({ data }) => {
      const id = localStorage.getItem('user_id');
      const name = data.employees?.find((employee: any) => employee.id === id)?.name;
      if (name) { localStorage.setItem('user_name', name); setUserName(name); }
    }).catch(() => {});
  }, [role]);
  const logout = () => {
    localStorage.removeItem('token');
    localStorage.removeItem('refresh_token');
    localStorage.removeItem('role');
    localStorage.removeItem('user_id');
    localStorage.removeItem('user_name');
    try { sessionStorage.removeItem('crm:login-popup'); } catch { /* private mode */ }
    try { localStorage.removeItem('crm:reminder-snooze-until'); } catch { /* private mode */ }
    navigate('/login', { replace: true });
  };
  return (
    <div className="flex h-screen overflow-hidden supports-[height:100dvh]:h-[100dvh]">
      {/* sidebar stays put while the centre page scrolls */}
      <aside className="scroll-thin w-60 shrink-0 hidden md:flex flex-col h-screen overflow-y-auto text-white bg-gradient-to-b from-graphite-500 via-graphite-700 to-graphite-800">
        <div className="px-5 py-5 flex items-center justify-center">
          <img src="/estar-logo.png" alt="E-Star" className="h-16 w-auto max-w-[220px] rounded-lg object-contain bg-white p-1.5 shadow-sm" />
        </div>
        <nav className="px-3 space-y-1 flex-1">
          {NAV.filter((n) => n.roles.includes(role)).map((n) => (
            <NavLink
              key={n.to}
              to={n.to}
              className={({ isActive }) =>
                `flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors ${
                  isActive
                    ? 'bg-brand-400 text-signalink font-semibold shadow'
                    : 'text-graphite-100 hover:bg-graphite-600 hover:text-white'
                }`
              }
            >
              <span className="w-5 text-center">{n.icon}</span>
              {n.label}
            </NavLink>
          ))}
        </nav>
        <div className="p-4 border-t border-white/10">
          <div className="text-[11px] text-graphite-200 uppercase tracking-wider mb-1">Signed in as</div>
          <div className="text-sm font-medium text-white">{userName}</div>
          <button onClick={logout} className="mt-3 text-xs text-graphite-200 hover:text-brand-400 underline underline-offset-2">
            Sign out
          </button>
        </div>
      </aside>

      {/* main */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col">
        {/* mobile nav */}
        <div className="md:hidden bg-graphite-700 text-white px-3 py-1.5 flex items-center justify-between gap-3 sticky top-0 z-30">
          <button
            type="button"
            onClick={() => setNavOpen(true)}
            aria-label="Open menu"
            aria-expanded={navOpen}
            aria-controls="mobile-nav"
            className="tap-target rounded-lg text-2xl leading-none hover:bg-graphite-600"
          >
            ☰
          </button>
          <img src="/estar-logo.png" alt="E-Star" className="h-11 w-auto max-w-[150px] rounded object-contain bg-white p-1 shrink-0" />
        </div>
        {navOpen && (
          <div className="md:hidden fixed inset-0 z-50">
            <div className="absolute inset-0 bg-black/50" onClick={() => setNavOpen(false)} aria-hidden="true" />
            <nav
              id="mobile-nav"
              aria-label="Main navigation"
              className="absolute inset-y-0 left-0 w-72 max-w-[85vw] flex flex-col bg-gradient-to-b from-graphite-700 via-graphite-800 to-graphite-900 text-white shadow-xl overscroll-contain"
            >
              <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-white/10 shrink-0">
                <img src="/estar-logo.png" alt="E-Star" className="h-10 w-auto max-w-[140px] rounded object-contain bg-white p-1" />
                <button
                  type="button"
                  onClick={() => setNavOpen(false)}
                  aria-label="Close menu"
                  className="tap-target rounded-lg text-2xl leading-none hover:bg-graphite-600"
                >
                  ×
                </button>
              </div>
              <div className="flex-1 min-h-0 overflow-y-auto scroll-thin px-3 py-3 space-y-1">
                {NAV.filter((n) => n.roles.includes(role)).map((n) => (
                  <NavLink
                    key={n.to}
                    to={n.to}
                    onClick={() => setNavOpen(false)}
                    className={({ isActive }) =>
                      `flex items-center gap-3 px-3 py-3 min-h-[44px] rounded-lg text-sm font-medium transition-colors ${
                        isActive
                          ? 'bg-brand-400 text-signalink font-semibold shadow'
                          : 'text-graphite-100 hover:bg-graphite-600 hover:text-white'
                      }`
                    }
                  >
                    <span className="w-5 text-center">{n.icon}</span>
                    {n.label}
                  </NavLink>
                ))}
              </div>
              <div className="p-4 border-t border-white/10 shrink-0">
                <div className="text-[11px] text-graphite-200 uppercase tracking-wider mb-1">Signed in as</div>
                <div className="text-sm font-medium text-white break-words">{userName}</div>
                <button onClick={logout} className="mt-3 min-h-[44px] text-xs text-graphite-200 hover:text-brand-400 underline underline-offset-2">
                  Sign out
                </button>
              </div>
            </nav>
          </div>
        )}
        {/* topbar */}
        <header className="relative bg-white border-b border-graphite-200 px-4 sm:px-6 py-3 flex items-center justify-between gap-2 shrink-0 z-10">
          <div className="flex items-center gap-3 min-w-0">
            <img src="/estar-logo.png" alt="E-Star" className="hidden md:block h-12 w-auto max-w-[170px] rounded object-contain" />
            <div className="text-xs sm:text-sm text-graphite-500 truncate">
              {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'short', year: 'numeric' })}
            </div>
          </div>
          <div className="flex items-center gap-3 sm:gap-4 shrink-0">
            {role === 'EMPLOYEE' && <span className="text-sm font-semibold text-graphite-700 truncate max-w-[140px] sm:max-w-none">{userName}</span>}
            <Link to="/notifications" className="tap-target relative text-xl" title="Notifications" aria-label="Notifications">
              🔔
              {unread > 0 && <span className="absolute -top-0.5 -right-0.5 w-2.5 h-2.5 bg-[#E03131] rounded-full" title={`${unread} unread`} />}
            </Link>
          </div>
        </header>
        <main className="flex-1 min-w-0 min-h-0 overflow-y-auto overflow-x-hidden scroll-thin p-3 sm:p-4 md:p-6 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:pb-[max(1rem,env(safe-area-inset-bottom))] md:pb-6">
          <div className="max-w-[1400px] w-full mx-auto min-w-0">
            <Outlet />
          </div>
        </main>
        {role === 'EMPLOYEE' && <EmployeeLoginPopup />}
        {role === 'EMPLOYEE' && <HourlyReminderPopup />}
      </div>
    </div>
  );
}
