import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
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

  useEffect(() => {
    let mounted = true;
    registerSessionExpiredHandler(() => {
      if (!mounted) return;
      setUser(null);
      setSessionExpiredNotice("Your session expired. Please sign in again to continue.");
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
  }, []);

  const setAuthenticatedUser = useCallback((u: UserSummary) => {
    setSessionExpiredNotice(null);
    setUser(u);
  }, []);

  const logout = useCallback(async () => {
    await authService.logout();
    setAccessToken(null);
    setUser(null);
  }, []);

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
