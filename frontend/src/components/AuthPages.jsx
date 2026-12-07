import React, { useEffect, useState } from "react";
import { KeyRound, ShieldCheck, Trash2 } from "lucide-react";
import { ApiError, fetchSessions, revokeUserSession } from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import {
  MAX_PASSWORD_LENGTH,
  MIN_PASSWORD_LENGTH,
  formatExpirationDateTime,
  validateEmailInput,
  validatePasswordInput,
} from "../utils/validation";

export function LoginPage({ onNavigate }) {
  const { authenticated, authMode, sessionNotice, clearSessionNotice, login } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (authenticated) {
      onNavigate("/dashboard");
    }
  }, [authenticated, onNavigate]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setError(null);
    clearSessionNotice();

    const emailErr = validateEmailInput(email);
    if (emailErr) {
      setError(emailErr);
      return;
    }
    if (!password) {
      setError("Please enter your password.");
      return;
    }

    setSubmitting(true);
    try {
      await login({ email: email.trim(), password });
      onNavigate("/dashboard");
    } catch (err) {
      setError(err?.message || "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section aria-labelledby="login-heading">
      <div className="header">
        <h1 id="login-heading">Sign In</h1>
        <p>Manage your shortened links, titles, expiration, and availability</p>
      </div>

      {authMode === "local_dev" && (
        <div className="info-banner" role="note">
          Local-development authentication mode is active. Email ownership verification and
          self-service password recovery require external email delivery before public deployment.
        </div>
      )}

      {sessionNotice && (
        <div className="error-banner" role="alert">
          {sessionNotice}
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate>
        <div className="form-group">
          <label htmlFor="login-email">Email Address</label>
          <input
            id="login-email"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={submitting}
            required
          />
        </div>

        <div className="form-group">
          <label htmlFor="login-password">Password</label>
          <input
            id="login-password"
            type="password"
            autoComplete="current-password"
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder="Enter your password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={submitting}
            required
          />
        </div>

        <button type="submit" className="submit-btn" disabled={submitting}>
          {submitting ? "Signing in..." : "Sign In"}
        </button>

        {error && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}
      </form>

      <p className="auth-switch">
        Need an account?{" "}
        <a
          href="/register"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("/register");
          }}
        >
          Register here
        </a>
      </p>
    </section>
  );
}

export function RegisterPage({ onNavigate }) {
  const { authenticated, authMode, register } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (authenticated) {
      onNavigate("/dashboard");
    }
  }, [authenticated, onNavigate]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (submitting) return;
    setError(null);

    const emailErr = validateEmailInput(email);
    if (emailErr) {
      setError(emailErr);
      return;
    }
    const pwdErr = validatePasswordInput(password, { minLength: MIN_PASSWORD_LENGTH });
    if (pwdErr) {
      setError(pwdErr);
      return;
    }
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }

    setSubmitting(true);
    try {
      await register({ email: email.trim(), password });
      onNavigate("/dashboard");
    } catch (err) {
      setError(err?.message || "Unable to create account.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section aria-labelledby="register-heading">
      <div className="header">
        <h1 id="register-heading">Create Account</h1>
        <p>Save and organize your links with ownership-based controls</p>
      </div>

      {authMode === "local_dev" && (
        <div className="info-banner" role="note">
          Local-development mode: email addresses are syntax-validated only and are not verified via
          email. Links created before signing in remain in browser-local history only.
        </div>
      )}

      <form onSubmit={handleSubmit} noValidate>
        <div className="form-group">
          <label htmlFor="register-email">Email Address</label>
          <input
            id="register-email"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={submitting}
            required
          />
        </div>

        <div className="form-group">
          <label htmlFor="register-password">Password</label>
          <input
            id="register-password"
            type="password"
            autoComplete="new-password"
            minLength={MIN_PASSWORD_LENGTH}
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder={`Minimum ${MIN_PASSWORD_LENGTH} characters`}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={submitting}
            aria-describedby="password-policy-hint"
            required
          />
          <div id="password-policy-hint" className="field-hint">
            Use {MIN_PASSWORD_LENGTH}–{MAX_PASSWORD_LENGTH} characters. Passphrases and password
            managers are supported.
          </div>
        </div>

        <div className="form-group">
          <label htmlFor="register-confirm-password">Confirm Password</label>
          <input
            id="register-confirm-password"
            type="password"
            autoComplete="new-password"
            minLength={MIN_PASSWORD_LENGTH}
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder="Re-enter your password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            disabled={submitting}
            required
          />
        </div>

        <button type="submit" className="submit-btn" disabled={submitting}>
          {submitting ? "Creating account..." : "Create Account"}
        </button>

        {error && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}
      </form>

      <p className="auth-switch">
        Already have an account?{" "}
        <a
          href="/login"
          onClick={(e) => {
            e.preventDefault();
            onNavigate("/login");
          }}
        >
          Sign in
        </a>
      </p>
    </section>
  );
}

export function AccountPage({ onNavigate }) {
  const {
    authenticated,
    loading: authLoading,
    user,
    authMode,
    ensureCsrf,
    changePassword,
    handleSessionExpired,
    refreshSession,
  } = useAuth();
  const [sessions, setSessions] = useState([]);
  const [sessionsLoading, setSessionsLoading] = useState(true);
  const [sessionError, setSessionError] = useState(null);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmNewPassword, setConfirmNewPassword] = useState("");
  const [pwdError, setPwdError] = useState(null);
  const [pwdSuccess, setPwdSuccess] = useState(null);
  const [pwdSubmitting, setPwdSubmitting] = useState(false);
  const [revokingId, setRevokingId] = useState(null);

  useEffect(() => {
    if (!authLoading && !authenticated) {
      onNavigate("/login");
    }
  }, [authLoading, authenticated, onNavigate]);

  const loadSessions = async () => {
    setSessionsLoading(true);
    setSessionError(null);
    try {
      const data = await fetchSessions();
      setSessions(data?.sessions || []);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setSessionError(err?.message || "Unable to load active sessions.");
    } finally {
      setSessionsLoading(false);
    }
  };

  useEffect(() => {
    if (authenticated) {
      loadSessions();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  if (authLoading || !authenticated) {
    return <p className="loading-state">Checking authentication...</p>;
  }

  const handlePasswordChange = async (e) => {
    e.preventDefault();
    if (pwdSubmitting) return;
    setPwdError(null);
    setPwdSuccess(null);

    if (!currentPassword) {
      setPwdError("Please enter your current password.");
      return;
    }
    const pwdErr = validatePasswordInput(newPassword, { minLength: MIN_PASSWORD_LENGTH });
    if (pwdErr) {
      setPwdError(pwdErr);
      return;
    }
    if (newPassword !== confirmNewPassword) {
      setPwdError("New passwords do not match.");
      return;
    }

    setPwdSubmitting(true);
    try {
      const res = await changePassword({ currentPassword, newPassword });
      setPwdSuccess(res?.message || "Password changed and previous sessions revoked.");
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      await loadSessions();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401 && err.message === "Authentication required.") {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setPwdError(err?.message || "Unable to change password.");
    } finally {
      setPwdSubmitting(false);
    }
  };

  const handleRevokeSession = async (sessionId, isCurrent) => {
    setRevokingId(sessionId);
    setSessionError(null);
    try {
      const token = await ensureCsrf();
      await revokeUserSession(sessionId, { csrfToken: token });
      if (isCurrent) {
        await refreshSession();
        onNavigate("/login");
        return;
      }
      await loadSessions();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setSessionError(err?.message || "Unable to revoke session.");
    } finally {
      setRevokingId(null);
    }
  };

  return (
    <section aria-labelledby="account-heading">
      <div className="header">
        <h1 id="account-heading">Account &amp; Security</h1>
        <p>Signed in as {user?.email}</p>
      </div>

      <div className="info-banner" role="note">
        <ShieldCheck size={15} className="inline-icon" />{" "}
        Auth mode: <strong>{authMode}</strong> · Account created:{" "}
        {user?.created_at ? formatExpirationDateTime(user.created_at) : "Active"}
      </div>

      <div className="account-block">
        <h2>
          <KeyRound size={16} className="inline-icon" /> Change Password
        </h2>
        <p className="field-hint">
          Updating your password immediately revokes all earlier sessions on other browsers or
          devices.
        </p>

        <form onSubmit={handlePasswordChange} noValidate>
          <div className="form-group">
            <label htmlFor="current-password">Current Password</label>
            <input
              id="current-password"
              type="password"
              autoComplete="current-password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              disabled={pwdSubmitting}
              required
            />
          </div>

          <div className="form-row">
            <div className="form-group">
              <label htmlFor="new-password">New Password</label>
              <input
                id="new-password"
                type="password"
                autoComplete="new-password"
                minLength={MIN_PASSWORD_LENGTH}
                maxLength={MAX_PASSWORD_LENGTH}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                disabled={pwdSubmitting}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="confirm-new-password">Confirm New Password</label>
              <input
                id="confirm-new-password"
                type="password"
                autoComplete="new-password"
                minLength={MIN_PASSWORD_LENGTH}
                maxLength={MAX_PASSWORD_LENGTH}
                value={confirmNewPassword}
                onChange={(e) => setConfirmNewPassword(e.target.value)}
                disabled={pwdSubmitting}
                required
              />
            </div>
          </div>

          <button type="submit" className="submit-btn" disabled={pwdSubmitting}>
            {pwdSubmitting ? "Updating..." : "Update Password"}
          </button>

          {pwdError && (
            <div className="error-banner" role="alert">
              {pwdError}
            </div>
          )}
          {pwdSuccess && (
            <div className="success-banner" role="status">
              {pwdSuccess}
            </div>
          )}
        </form>
      </div>

      <div className="account-block">
        <h2>Active Sessions ({sessions.length})</h2>
        {sessionError && (
          <div className="error-banner" role="alert">
            {sessionError}
          </div>
        )}
        {sessionsLoading ? (
          <p className="loading-state">Loading active sessions...</p>
        ) : sessions.length === 0 ? (
          <p className="history-empty">No active sessions found.</p>
        ) : (
          <ul className="history-list">
            {sessions.map((sess) => (
              <li key={sess.id} className="history-item">
                <div className="history-item-top">
                  <span className="session-id">
                    Session {sess.id.slice(0, 8)}…{" "}
                    {sess.is_current && <span className="badge badge-permanent">Current</span>}
                  </span>
                  <button
                    type="button"
                    className="action-btn danger-btn"
                    disabled={revokingId === sess.id}
                    onClick={() => handleRevokeSession(sess.id, sess.is_current)}
                  >
                    <Trash2 size={14} />
                    {revokingId === sess.id ? "Revoking..." : "Revoke"}
                  </button>
                </div>
                <div className="history-dest">
                  {sess.user_agent || "Browser session"} · Last seen:{" "}
                  {formatExpirationDateTime(sess.last_seen_at)} · Expires:{" "}
                  {formatExpirationDateTime(sess.idle_expires_at)}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
