import { apiRequest, refreshAccessToken, setAccessToken } from "@/services/apiClient";
import type {
  EmployeeCheckEmailResponse,
  HealthResponse,
  LoginResponse,
  MfaConfirmResponse,
  MfaDisableResponse,
  MfaRecoveryRegenerateResponse,
  MfaSetupResponse,
  MfaStatusResponse,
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
    if (res.access_token) {
      setAccessToken(res.access_token);
    }
    return res;
  },

  async verifyMfa(challenge_token: string, code: string): Promise<LoginResponse> {
    const res = await apiRequest<LoginResponse>("/api/auth/mfa/verify", {
      method: "POST",
      body: { challenge_token, code },
      skipAuth: true,
    });
    if (res.access_token) {
      setAccessToken(res.access_token);
    }
    return res;
  },

  getAdminMfaStatus(signal?: AbortSignal): Promise<MfaStatusResponse> {
    return apiRequest<MfaStatusResponse>("/api/auth/admin/mfa/status", { signal });
  },

  setupAdminMfa(): Promise<MfaSetupResponse> {
    return apiRequest<MfaSetupResponse>("/api/auth/admin/mfa/setup", {
      method: "POST",
      body: {},
    });
  },

  async confirmAdminMfa(current_password: string, code: string): Promise<MfaConfirmResponse> {
    const res = await apiRequest<MfaConfirmResponse>("/api/auth/admin/mfa/confirm", {
      method: "POST",
      body: { current_password, code },
    });
    setAccessToken(res.access_token);
    return res;
  },

  async regenerateAdminRecoveryCodes(
    current_password: string,
    code: string,
  ): Promise<MfaRecoveryRegenerateResponse> {
    const res = await apiRequest<MfaRecoveryRegenerateResponse>(
      "/api/auth/admin/mfa/recovery-codes/regenerate",
      {
        method: "POST",
        body: { current_password, code },
      },
    );
    setAccessToken(res.access_token);
    return res;
  },

  async disableAdminMfa(current_password: string, code: string): Promise<MfaDisableResponse> {
    const res = await apiRequest<MfaDisableResponse>("/api/auth/admin/mfa/disable", {
      method: "POST",
      body: { current_password, code },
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
