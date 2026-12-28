import { lazy, Suspense, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider } from "@/app/AuthContext";
import { ThemeProvider } from "@/app/ThemeContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { RouteErrorBoundary } from "@/components/RouteErrorBoundary";
import { AdminLoginPage } from "@/pages/AdminLoginPage";
import { EmployeeLoginPage } from "@/pages/EmployeeLoginPage";
import { LandingPage } from "@/pages/LandingPage";

const AdminLayout = lazy(async () => {
  const module = await import("@/layouts/AdminLayout");
  return { default: module.AdminLayout };
});
const AdminAnalyticsPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminAnalyticsPage");
  return { default: module.AdminAnalyticsPage };
});
const AdminConversationsPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminConversationsPage");
  return { default: module.AdminConversationsPage };
});
const AdminDocumentsPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminDocumentsPage");
  return { default: module.AdminDocumentsPage };
});
const AdminEmployeesPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminEmployeesPage");
  return { default: module.AdminEmployeesPage };
});
const AdminFeedbackPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminFeedbackPage");
  return { default: module.AdminFeedbackPage };
});
const AdminOverviewPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminOverviewPage");
  return { default: module.AdminOverviewPage };
});
const AdminSettingsPage = lazy(async () => {
  const module = await import("@/pages/admin/AdminSettingsPage");
  return { default: module.AdminSettingsPage };
});
const EmployeeChatPage = lazy(async () => {
  const module = await import("@/pages/EmployeeChatPage");
  return { default: module.EmployeeChatPage };
});

function LazyRoute({ children, label }: { children: ReactNode; label: string }) {
  return (
    <RouteErrorBoundary>
      <Suspense
        fallback={
          <div
            role="status"
            aria-live="polite"
            className="flex min-h-48 items-center justify-center text-sm text-muted-foreground"
          >
            {label}
          </div>
        }
      >
        {children}
      </Suspense>
    </RouteErrorBoundary>
  );
}

const defaultQueryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login/admin" element={<AdminLoginPage />} />
      <Route path="/login/employee" element={<EmployeeLoginPage />} />

      <Route element={<ProtectedRoute allowedRole="employee" />}>
        <Route
          path="/employee/chat"
          element={
            <LazyRoute label="Loading employee workspace…">
              <EmployeeChatPage />
            </LazyRoute>
          }
        />
      </Route>

      <Route element={<ProtectedRoute allowedRole="admin" />}>
        <Route
          path="/admin"
          element={
            <LazyRoute label="Loading administrator console…">
              <AdminLayout />
            </LazyRoute>
          }
        >
          <Route index element={<Navigate to="overview" replace />} />
          <Route
            path="overview"
            element={
              <LazyRoute label="Loading overview…">
                <AdminOverviewPage />
              </LazyRoute>
            }
          />
          <Route
            path="documents"
            element={
              <LazyRoute label="Loading documents…">
                <AdminDocumentsPage />
              </LazyRoute>
            }
          />
          <Route
            path="employees"
            element={
              <LazyRoute label="Loading employees…">
                <AdminEmployeesPage />
              </LazyRoute>
            }
          />
          <Route
            path="conversations"
            element={
              <LazyRoute label="Loading conversations…">
                <AdminConversationsPage />
              </LazyRoute>
            }
          />
          <Route
            path="feedback"
            element={
              <LazyRoute label="Loading feedback…">
                <AdminFeedbackPage />
              </LazyRoute>
            }
          />
          <Route
            path="analytics"
            element={
              <LazyRoute label="Loading analytics…">
                <AdminAnalyticsPage />
              </LazyRoute>
            }
          />
          <Route
            path="settings"
            element={
              <LazyRoute label="Loading settings…">
                <AdminSettingsPage />
              </LazyRoute>
            }
          />
        </Route>
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={defaultQueryClient}>
      <ThemeProvider>
        <AuthProvider>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </AuthProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
