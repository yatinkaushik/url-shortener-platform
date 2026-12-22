import React, { useCallback, useEffect, useState } from "react";
import {
  changeAccountPassword,
  fetchAuthStatus,
  fetchCsrfToken,
  loginAccount,
  logoutAccount,
  registerAccount,
} from "../api/urlShortenerApi";
import { AuthContext } from "./authState";

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [authenticated, setAuthenticated] = useState(false);
  const [csrfToken, setCsrfToken] = useState(null);
  const [authMode, setAuthMode] = useState("local_dev");
  const [registrationMode, setRegistrationMode] = useState("open");
  const [loading, setLoading] = useState(true);
  const [sessionNotice, setSessionNotice] = useState(null);

  const applyAuthStatus = useCallback((statusData) => {
    setAuthenticated(Boolean(statusData?.authenticated));
    setUser(statusData?.user || null);
    if (statusData?.csrf_token) {
      setCsrfToken(statusData.csrf_token);
    }
    if (statusData?.auth_mode) {
      setAuthMode(statusData.auth_mode);
    }
    if (statusData?.registration_mode) {
      setRegistrationMode(statusData.registration_mode);
    }
  }, []);

  const refreshSession = useCallback(async () => {
    try {
      const data = await fetchAuthStatus();
      applyAuthStatus(data);
      return data;
    } catch {
      setAuthenticated(false);
      setUser(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, [applyAuthStatus]);

  useEffect(() => {
    let active = true;
    fetchAuthStatus()
      .then((data) => {
        if (active) applyAuthStatus(data);
      })
      .catch(() => {
        if (active) {
          setAuthenticated(false);
          setUser(null);
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [applyAuthStatus]);

  const ensureCsrf = useCallback(async () => {
    if (csrfToken) return csrfToken;
    const data = await fetchCsrfToken();
    if (data?.csrf_token) {
      setCsrfToken(data.csrf_token);
      return data.csrf_token;
    }
    return null;
  }, [csrfToken]);

  const register = useCallback(
    async ({ email, password, inviteCode }) => {
      const token = await ensureCsrf();
      const data = await registerAccount({ email, password, inviteCode, csrfToken: token });
      setSessionNotice(null);
      applyAuthStatus(data);
      return data;
    },
    [applyAuthStatus, ensureCsrf]
  );

  const login = useCallback(
    async ({ email, password }) => {
      const token = await ensureCsrf();
      const data = await loginAccount({ email, password, csrfToken: token });
      setSessionNotice(null);
      applyAuthStatus(data);
      return data;
    },
    [applyAuthStatus, ensureCsrf]
  );

  const logout = useCallback(async () => {
    const token = await ensureCsrf();
    try {
      const data = await logoutAccount({ csrfToken: token });
      applyAuthStatus(data);
    } catch {
      setAuthenticated(false);
      setUser(null);
      setCsrfToken(null);
      await refreshSession();
    }
  }, [applyAuthStatus, ensureCsrf, refreshSession]);

  const changePassword = useCallback(
    async ({ currentPassword, newPassword }) => {
      const token = await ensureCsrf();
      const data = await changeAccountPassword({
        currentPassword,
        newPassword,
        csrfToken: token,
      });
      if (data?.csrf_token) {
        setCsrfToken(data.csrf_token);
      }
      return data;
    },
    [ensureCsrf]
  );

  const handleSessionExpired = useCallback(async () => {
    setAuthenticated(false);
    setUser(null);
    setSessionNotice("Your session expired or was revoked. Please log in again.");
    await refreshSession();
  }, [refreshSession]);

  const clearSessionNotice = useCallback(() => {
    setSessionNotice(null);
  }, []);

  const value = {
    user,
    authenticated,
    csrfToken,
    authMode,
    registrationMode,
    loading,
    sessionNotice,
    register,
    login,
    logout,
    changePassword,
    refreshSession,
    ensureCsrf,
    handleSessionExpired,
    clearSessionNotice,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
