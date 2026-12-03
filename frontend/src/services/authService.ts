import { apiRequest, refreshAccessToken, setAccessToken } from "@/services/apiClient";
import type {
  EmployeeCheckEmailResponse,
  HealthResponse,
  LoginResponse,
  UserSummary,
} from "@/types/api";

export const authService = {
  checkHealth(signal?: AbortSignal): Promise<HealthResponse> {
    return apiRequest<HealthResponse>("/health", { skipAuth: true, signal });
  },

  async login(email: string, password: string): Promise<LoginResponse> {
    const res = await apiRequest<LoginResponse>("/api/auth/login", {
      method: "POST",
      body: { email, password },
      skipAuth: true,
    });
    setAccessToken(res.access_token);
    return res;
  },

  checkEmployeeEmail(email: string): Promise<EmployeeCheckEmailResponse> {
    return apiRequest<EmployeeCheckEmailResponse>("/api/auth/employee/check-email", {
      method: "POST",
      body: { email },
      skipAuth: true,
    });
  },

  async activateEmployee(payload: {
    email: string;
    activation_code: string;
    full_name: string;
    password: string;
  }): Promise<LoginResponse> {
    const res = await apiRequest<LoginResponse>("/api/auth/employee/activate", {
      method: "POST",
      body: payload,
      skipAuth: true,
    });
    setAccessToken(res.access_token);
    return res;
  },

  async restoreSession(): Promise<UserSummary | null> {
    const token = await refreshAccessToken();
    if (!token) {
      return null;
    }
    try {
      return await apiRequest<UserSummary>("/api/auth/me", { retryOnUnauthorized: false });
    } catch {
      setAccessToken(null);
      return null;
    }
  },

  getMe(): Promise<UserSummary> {
    return apiRequest<UserSummary>("/api/auth/me");
  },

  async logout(): Promise<void> {
    try {
      await apiRequest<{ logged_out: boolean }>("/api/auth/logout", {
        method: "POST",
        body: {},
        skipAuth: true,
      });
    } finally {
      setAccessToken(null);
    }
  },
};
