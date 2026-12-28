import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { registerSessionExpiredHandler, setAccessToken } from "@/services/apiClient";
import { authService } from "@/services/authService";
import type { UserSummary } from "@/types/api";

interface AuthContextValue {
  user: UserSummary | null;
  isLoadingSession: boolean;
  sessionExpiredNotice: string | null;
  clearSessionNotice: () => void;
  setAuthenticatedUser: (user: UserSummary) => void;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<UserSummary | null>(null);
  const [isLoadingSession, setIsLoadingSession] = useState(true);
  const [sessionExpiredNotice, setSessionExpiredNotice] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const clearClientSession = useCallback((notice: string | null) => {
    setAccessToken(null);
    queryClient.clear();
    setUser(null);
    setSessionExpiredNotice(notice);
  }, [queryClient]);

  useEffect(() => {
    let mounted = true;
    registerSessionExpiredHandler(() => {
      if (!mounted) return;
      clearClientSession("Your session expired. Please sign in again to continue.");
    });

    authService
      .restoreSession()
      .then((restored) => {
        if (mounted) {
          setUser(restored);
        }
      })
      .finally(() => {
        if (mounted) {
          setIsLoadingSession(false);
        }
      });

    return () => {
      mounted = false;
      registerSessionExpiredHandler(null);
    };
  }, [clearClientSession]);

  const setAuthenticatedUser = useCallback((u: UserSummary) => {
    queryClient.clear();
    setSessionExpiredNotice(null);
    setUser(u);
  }, [queryClient]);

  const logout = useCallback(async () => {
    try {
      await authService.logout();
    } catch {
      // Clear local credentials and cached data even when backend logout fails.
    } finally {
      clearClientSession(null);
    }
  }, [clearClientSession]);

  const clearSessionNotice = useCallback(() => setSessionExpiredNotice(null), []);

  return (
    <AuthContext.Provider
      value={{
        user,
        isLoadingSession,
        sessionExpiredNotice,
        clearSessionNotice,
        setAuthenticatedUser,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider.");
  }
  return ctx;
}
