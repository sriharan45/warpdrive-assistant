import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider } from "@/app/AuthContext";
import { ThemeProvider } from "@/app/ThemeContext";
import { ProtectedRoute } from "@/components/ProtectedRoute";
import { AdminLayout } from "@/layouts/AdminLayout";
import { AdminAnalyticsPage } from "@/pages/admin/AdminAnalyticsPage";
import { AdminConversationsPage } from "@/pages/admin/AdminConversationsPage";
import { AdminDocumentsPage } from "@/pages/admin/AdminDocumentsPage";
import { AdminEmployeesPage } from "@/pages/admin/AdminEmployeesPage";
import { AdminFeedbackPage } from "@/pages/admin/AdminFeedbackPage";
import { AdminOverviewPage } from "@/pages/admin/AdminOverviewPage";
import { AdminSettingsPage } from "@/pages/admin/AdminSettingsPage";
import { AdminLoginPage } from "@/pages/AdminLoginPage";
import { EmployeeChatPage } from "@/pages/EmployeeChatPage";
import { EmployeeLoginPage } from "@/pages/EmployeeLoginPage";
import { LandingPage } from "@/pages/LandingPage";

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
        <Route path="/employee/chat" element={<EmployeeChatPage />} />
      </Route>

      <Route element={<ProtectedRoute allowedRole="admin" />}>
        <Route path="/admin" element={<AdminLayout />}>
          <Route index element={<Navigate to="overview" replace />} />
          <Route path="overview" element={<AdminOverviewPage />} />
          <Route path="documents" element={<AdminDocumentsPage />} />
          <Route path="employees" element={<AdminEmployeesPage />} />
          <Route path="conversations" element={<AdminConversationsPage />} />
          <Route path="feedback" element={<AdminFeedbackPage />} />
          <Route path="analytics" element={<AdminAnalyticsPage />} />
          <Route path="settings" element={<AdminSettingsPage />} />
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
