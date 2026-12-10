import React, { Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom';
import { ToastProvider } from './context/ToastContext';
import { AuthProvider } from './context/AuthContext';
import { PlatformAuthProvider, usePlatformAuth } from './context/PlatformAuthContext';
import { LanguageProvider } from './context/LanguageContext';
import { AppLayout } from './layouts/AppLayout';
import { ProtectedRoute } from './components/common/ProtectedRoute';
import { AdminRoute } from './components/common/AdminRoute';

// Core Eager Pages (Instant First Paint for Sign-in & Dashboard/Workers)
import { Login } from './pages/Login';
import { VerifyEmail } from './pages/VerifyEmail';
import { AccessLocked } from './pages/AccessLocked';
import { Dashboard } from './pages/Dashboard';
import { Workers } from './pages/Workers';
import { NotFound } from './pages/NotFound';
import { DevConsoleLogin } from './pages/DevConsoleLogin';

const DevConsole = React.lazy(() => import('./pages/DevConsole').then((m) => ({ default: m.DevConsole })));

// Code-split Lazy Pages (Loaded on demand to minimize initial bundle size and maximize throughput)
const WorkerProfile = React.lazy(() => import('./pages/WorkerProfile').then((m) => ({ default: m.WorkerProfile })));
const Items = React.lazy(() => import('./pages/Items').then((m) => ({ default: m.Items })));
const Reports = React.lazy(() => import('./pages/Reports').then((m) => ({ default: m.Reports })));
const Settings = React.lazy(() => import('./pages/Settings').then((m) => ({ default: m.Settings })));
const ManagerAccessControl = React.lazy(() => import('./pages/ManagerAccessControl').then((m) => ({ default: m.ManagerAccessControl })));

import { useAuth } from './context/AuthContext';

// Sleek Brand Loader for Lazy Routes
const PageLoadingFallback: React.FC = () => (
  <div className="min-h-[45vh] flex flex-col items-center justify-center py-16 animate-in fade-in duration-200">
    <div className="w-9 h-9 border-3 border-[#A20D38]/20 border-t-[#A20D38] rounded-full animate-spin" />
    <span className="mt-3.5 text-xs font-semibold text-[#786773] tracking-wide animate-pulse">
      Loading BandhSetu...
    </span>
  </div>
);

// Role-aware root route: Manager lands on Workers directly; Admin lands on Dashboard
const HomeRoute: React.FC = () => {
  const { role } = useAuth();
  if (role === 'manager') {
    return <Navigate to="/workers" replace />;
  }
  return <Dashboard />;
};

// Isolated Platform Guard: blocks unauthenticated or company-only sessions
const PlatformRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { isPlatformAuthenticated, isPlatformLoading } = usePlatformAuth();
  const location = useLocation();
  if (isPlatformLoading) return <PageLoadingFallback />;
  if (!isPlatformAuthenticated) {
    const safeFrom =
      location.pathname.startsWith('/dev-console') &&
      location.pathname !== '/dev-console/login' &&
      !location.pathname.includes('//')
        ? location.pathname
        : '/dev-console';
    if (safeFrom !== '/dev-console') {
      sessionStorage.setItem('bandhsetu_platform_next', safeFrom);
    }
    return <Navigate to="/dev-console/login" replace state={{ from: safeFrom }} />;
  }
  return <>{children}</>;
};

export const App: React.FC = () => {
  return (
    <ToastProvider>
      <LanguageProvider>
        <AuthProvider>
          <PlatformAuthProvider>
            <BrowserRouter>
              <Suspense fallback={<PageLoadingFallback />}>
                <Routes>
                  {/* Isolated Internal Platform Console Routes (Hidden from company navigation) */}
                  <Route path="/dev-console/login" element={<DevConsoleLogin />} />
                  <Route
                    path="/dev-console/companies/:companyCode"
                    element={
                      <PlatformRoute>
                        <DevConsole />
                      </PlatformRoute>
                    }
                  />
                  <Route
                    path="/dev-console/incidents/:incidentId"
                    element={
                      <PlatformRoute>
                        <DevConsole />
                      </PlatformRoute>
                    }
                  />
                  <Route
                    path="/dev-console/alerts"
                    element={
                      <PlatformRoute>
                        <DevConsole />
                      </PlatformRoute>
                    }
                  />
                  <Route
                    path="/dev-console"
                    element={
                      <PlatformRoute>
                        <DevConsole />
                      </PlatformRoute>
                    }
                  />

                  {/* Public Auth Routes */}
                <Route path="/login" element={<Login />} />
                <Route path="/verify-email" element={<VerifyEmail />} />
                <Route path="/access-locked" element={<AccessLocked />} />

                {/* Protected App Shell */}
                <Route
                  path="/"
                  element={
                    <ProtectedRoute>
                      <AppLayout />
                    </ProtectedRoute>
                  }
                >
                  <Route index element={<HomeRoute />} />
                  <Route path="dashboard" element={<HomeRoute />} />

                  {/* Accessible by Manager & Admin */}
                  <Route path="workers" element={<Workers />} />
                  <Route path="workers/:id" element={<WorkerProfile />} />
                  <Route path="settings" element={<Settings />} />

                  {/* Admin Exclusive Routes - Managers cannot access */}
                  <Route
                    path="items"
                    element={
                      <AdminRoute>
                        <Items />
                      </AdminRoute>
                    }
                  />
                  <Route
                    path="reports"
                    element={
                      <AdminRoute>
                        <Reports />
                      </AdminRoute>
                    }
                  />
                  <Route
                    path="managers"
                    element={
                      <AdminRoute>
                        <ManagerAccessControl />
                      </AdminRoute>
                    }
                  />

                  {/* Redirects for decommissioned routes */}
                  <Route path="batches" element={<Navigate to="/workers" replace />} />
                  <Route path="payments" element={<Navigate to="/workers" replace />} />
                  <Route path="inventory" element={<Navigate to="/items" replace />} />

                  <Route path="*" element={<NotFound />} />
                </Route>
                </Routes>
              </Suspense>
            </BrowserRouter>
          </PlatformAuthProvider>
        </AuthProvider>
      </LanguageProvider>
    </ToastProvider>
  );
};

export default App;
