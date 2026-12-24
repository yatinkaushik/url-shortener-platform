import React, { useEffect, useState } from "react";
import {
  Database,
  Info,
  KeyRound,
  LogOut,
  Monitor,
  Palette,
  ShieldCheck,
  Trash2,
} from "lucide-react";
import { ApiError, fetchSessions, revokeUserSession } from "../api/urlShortenerApi";
import { useAuth } from "../context/authState";
import { useTheme } from "../context/themeState";
import {
  MAX_PASSWORD_LENGTH,
  MIN_PASSWORD_LENGTH,
  formatExpirationDateTime,
  validatePasswordInput,
} from "../utils/validation";
import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmationDialog,
  EmptyState,
  PageHeader,
  PasswordInput,
  Skeleton,
  Switch,
  Tabs,
} from "./ui";

export function AccountPage({ onNavigate, onNotify }) {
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
  const [confirmRevokeSess, setConfirmRevokeSess] = useState(null);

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
    return (
      <div className="page-loading-stack" aria-label="Checking authentication">
        <Skeleton variant="card" />
        <Skeleton variant="row" />
      </div>
    );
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
      const msg = res?.message || "Password changed and previous sessions revoked.";
      setPwdSuccess(msg);
      onNotify?.(msg);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmNewPassword("");
      await loadSessions();
    } catch (err) {
      if (
        err instanceof ApiError &&
        err.status === 401 &&
        err.message === "Authentication required."
      ) {
        await handleSessionExpired();
        onNavigate("/login");
        return;
      }
      setPwdError(err?.message || "Unable to change password.");
    } finally {
      setPwdSubmitting(false);
    }
  };

  const handleRevokeSession = async (sess) => {
    if (!sess) return;
    setRevokingId(sess.id);
    setSessionError(null);
    try {
      const token = await ensureCsrf();
      await revokeUserSession(sess.id, { csrfToken: token });
      setConfirmRevokeSess(null);
      if (sess.is_current) {
        await refreshSession();
        onNavigate("/login");
        return;
      }
      onNotify?.("Session revoked.");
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
      <PageHeader
        id="account-heading"
        icon={ShieldCheck}
        title="Account & Security"
        description={`Signed in as ${user?.email || ""}`}
        actions={
          <Button size="sm" onClick={() => onNavigate("/settings")}>
            Preferences &amp; Settings
          </Button>
        }
      />

      <p className="ui-notice-subtle" role="note">
        <Info size={13} aria-hidden="true" />
        <span>
          Mode: <strong>{authMode}</strong> · Member since{" "}
          {user?.created_at ? formatExpirationDateTime(user.created_at) : "Active"}. Email changes,
          2FA, and password recovery require outbound email delivery.
        </span>
      </p>

      <div className="two-col-grid">
        <Card>
          <h2 className="section-title">
            <KeyRound size={17} aria-hidden="true" />
            <span>Change Password</span>
          </h2>
          <p className="ui-hint mb-4">
            Updating your password immediately revokes all earlier sessions on other browsers or
            devices.
          </p>

          <form onSubmit={handlePasswordChange} noValidate>
            <PasswordInput
              id="current-password"
              label="Current Password"
              autoComplete="current-password"
              value={currentPassword}
              onChange={(e) => setCurrentPassword(e.target.value)}
              disabled={pwdSubmitting}
              required
            />

            <PasswordInput
              id="new-password"
              label="New Password"
              autoComplete="new-password"
              minLength={MIN_PASSWORD_LENGTH}
              maxLength={MAX_PASSWORD_LENGTH}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              disabled={pwdSubmitting}
              required
            />

            <PasswordInput
              id="confirm-new-password"
              label="Confirm New Password"
              autoComplete="new-password"
              minLength={MIN_PASSWORD_LENGTH}
              maxLength={MAX_PASSWORD_LENGTH}
              value={confirmNewPassword}
              onChange={(e) => setConfirmNewPassword(e.target.value)}
              disabled={pwdSubmitting}
              required
            />

            <Button type="submit" variant="primary" disabled={pwdSubmitting}>
              {pwdSubmitting ? "Updating..." : "Update Password"}
            </Button>

            {pwdError && (
              <Alert variant="error" className="mt-4">
                {pwdError}
              </Alert>
            )}
            {pwdSuccess && (
              <Alert variant="success" className="mt-4">
                {pwdSuccess}
              </Alert>
            )}
          </form>
        </Card>

        <Card className="breakdown-card">
          <div className="breakdown-card-header">
            <h2 className="section-title">
              <Monitor size={15} className="text-muted-icon" aria-hidden="true" />
              <span>Active Sessions ({sessions.length})</span>
            </h2>
          </div>
          {sessionError && (
            <div className="breakdown-card-body">
              <Alert variant="error">{sessionError}</Alert>
            </div>
          )}
          {sessionsLoading ? (
            <div className="page-loading-stack breakdown-card-body">
              <Skeleton variant="row" />
              <Skeleton variant="row" />
            </div>
          ) : sessions.length === 0 ? (
            <EmptyState
              icon={LogOut}
              title="No active sessions found"
              description="Refresh the page or sign in again to inspect current session details."
            />
          ) : (
            <ul className="breakdown-list">
              {sessions.map((sess) => (
                <li key={sess.id} className="breakdown-item">
                  <div className="history-item-top">
                    <span className="session-id">
                      {sess.id.slice(0, 8)}…{" "}
                      {sess.is_current && <Badge tone="active">Current</Badge>}
                    </span>
                    <Button
                      size="sm"
                      variant="danger"
                      disabled={revokingId === sess.id}
                      onClick={() => setConfirmRevokeSess(sess)}
                    >
                      <Trash2 size={13} aria-hidden="true" />
                      <span>{revokingId === sess.id ? "Revoking..." : "Revoke"}</span>
                    </Button>
                  </div>
                  <div className="ui-hint">
                    {sess.user_agent || "Browser session"} · Last seen{" "}
                    {formatExpirationDateTime(sess.last_seen_at)} · Exp{" "}
                    {formatExpirationDateTime(sess.idle_expires_at)}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      <ConfirmationDialog
        open={Boolean(confirmRevokeSess)}
        title={
          confirmRevokeSess?.is_current ? "Revoke your current session?" : "Revoke this session?"
        }
        description={
          confirmRevokeSess?.is_current
            ? "Revoking your active session will immediately sign you out on this browser."
            : "The selected browser session will be invalidated immediately."
        }
        confirmLabel="Confirm revoke"
        destructive
        busy={Boolean(revokingId)}
        onConfirm={() => handleRevokeSession(confirmRevokeSess)}
        onClose={() => setConfirmRevokeSess(null)}
      />
    </section>
  );
}

export function SettingsPage({
  onNavigate,
  historyCount,
  historyEnabled,
  onToggleHistory,
  onClearHistory,
}) {
  const { authenticated, loading: authLoading, user } = useAuth();
  const { theme, resolvedTheme, setTheme } = useTheme();
  const [confirmClearOpen, setConfirmClearOpen] = useState(false);

  useEffect(() => {
    if (!authLoading && !authenticated) {
      onNavigate("/login");
    }
  }, [authLoading, authenticated, onNavigate]);

  if (authLoading || !authenticated) {
    return (
      <div className="page-loading-stack">
        <Skeleton variant="card" />
      </div>
    );
  }

  return (
    <section aria-labelledby="settings-heading">
      <PageHeader
        id="settings-heading"
        icon={Palette}
        title="Preferences & Privacy Settings"
        description="Customize your interface theme and manage browser-local guest history storage."
        actions={
          <Button size="sm" onClick={() => onNavigate("/account")}>
            Account &amp; Sessions
          </Button>
        }
      />

      <div className="two-col-grid">
        <Card>
          <h2 className="section-title">
            <Palette size={17} aria-hidden="true" />
            <span>Appearance Theme</span>
          </h2>
          <p className="ui-hint mb-4">
            Choose Light, Dark, or follow your operating system preference automatically (currently{" "}
            <strong>{resolvedTheme}</strong>).
          </p>

          <Tabs
            label="Theme preference"
            items={[
              { value: "system", label: "System" },
              { value: "light", label: "Light" },
              { value: "dark", label: "Dark" },
            ]}
            activeValue={theme}
            onChange={setTheme}
          />
        </Card>

        <Card>
          <h2 className="section-title">
            <Database size={17} aria-hidden="true" />
            <span>Browser-Local History &amp; Privacy</span>
          </h2>
          <p className="ui-hint mb-4">
            Account links ({user?.email}) are stored privately on the server. Guest links created on
            the Shorten page while signed out are stored strictly in this browser&apos;s
            localStorage (up to 100 entries) and never sent to any third party.
          </p>

          <Switch
            id="settings-history-toggle"
            label="Save guest link history in browser localStorage"
            description={`${historyCount} local ${historyCount === 1 ? "entry" : "entries"} currently saved in this browser.`}
            checked={historyEnabled}
            onChange={onToggleHistory}
          />

          {historyCount > 0 && (
            <div className="mt-4">
              <Button size="sm" variant="danger" onClick={() => setConfirmClearOpen(true)}>
                <Trash2 size={14} aria-hidden="true" />
                Clear local browser history ({historyCount})
              </Button>
            </div>
          )}
        </Card>
      </div>

      <ConfirmationDialog
        open={confirmClearOpen}
        title="Clear browser-local link history?"
        description="This removes only localStorage entries in this browser and never deletes server-stored shortened links."
        confirmLabel="Confirm clear"
        destructive
        onConfirm={() => {
          onClearHistory();
          setConfirmClearOpen(false);
        }}
        onClose={() => setConfirmClearOpen(false)}
      />
    </section>
  );
}
