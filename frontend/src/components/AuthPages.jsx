import React, { useEffect, useMemo, useState } from "react";
import { Check, Info } from "lucide-react";
import { useAuth } from "../context/authState";
import { BrandMark } from "./Navbar";
import {
  MAX_PASSWORD_LENGTH,
  MIN_PASSWORD_LENGTH,
  validateEmailInput,
  validatePasswordInput,
} from "../utils/validation";
import { Alert, Button, Card, Input, PasswordInput } from "./ui";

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
    <section className="auth-shell" aria-labelledby="login-heading">
      <Card className="auth-card">
        <div className="auth-brand-row" aria-hidden="true">
          <BrandMark />
        </div>
        <div className="auth-header">
          <h1 id="login-heading">Sign In</h1>
          <p>Access your links, analytics, and active sessions.</p>
        </div>

        {authMode === "local_dev" && (
          <p className="ui-notice-subtle" role="note">
            <Info size={13} aria-hidden="true" />
            <span>
              Local dev mode — email verification and password recovery are disabled.
            </span>
          </p>
        )}

        {sessionNotice && <Alert variant="error">{sessionNotice}</Alert>}

        <form onSubmit={handleSubmit} noValidate>
          <Input
            id="login-email"
            type="email"
            label="Email Address"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            disabled={submitting}
            required
          />

          <PasswordInput
            id="login-password"
            label="Password"
            autoComplete="current-password"
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder="Enter your password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={submitting}
            required
          />

          <Button
            type="submit"
            variant="primary"
            size="lg"
            fullWidth
            className="submit-btn"
            disabled={submitting}
          >
            {submitting ? "Signing in..." : "Sign In"}
          </Button>

            {error && (
              <Alert variant="error" className="mt-4">
                {error}
              </Alert>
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
      </Card>
    </section>
  );
}

export function RegisterPage({ onNavigate }) {
  const { authenticated, authMode, registrationMode, register } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [error, setError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (authenticated) {
      onNavigate("/dashboard");
    }
  }, [authenticated, onNavigate]);

  const policyChecks = useMemo(
    () => [
      {
        label: `Minimum length: ${MIN_PASSWORD_LENGTH} characters`,
        met: password.length >= MIN_PASSWORD_LENGTH,
      },
      {
        label: `Maximum length: ${MAX_PASSWORD_LENGTH} characters`,
        met: password.length > 0 && password.length <= MAX_PASSWORD_LENGTH,
      },
      {
        label: "Confirmation password matches",
        met: Boolean(password) && password === confirmPassword,
      },
    ],
    [confirmPassword, password]
  );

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
    if (registrationMode === "invite_only" && !inviteCode.trim()) {
      setError("Please enter your invitation code.");
      return;
    }

    setSubmitting(true);
    try {
      await register({
        email: email.trim(),
        password,
        inviteCode: inviteCode.trim() || undefined,
      });
      onNavigate("/dashboard");
    } catch (err) {
      setError(err?.message || "Unable to create account.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section className="auth-shell" aria-labelledby="register-heading">
      <Card className="auth-card">
        <div className="auth-brand-row" aria-hidden="true">
          <BrandMark />
        </div>
        <div className="auth-header">
          <h1 id="register-heading">Create Account</h1>
          <p>Manage owned links and view click analytics.</p>
        </div>

        {authMode === "local_dev" && (
          <p className="ui-notice-subtle" role="note">
            <Info size={13} aria-hidden="true" />
            <span>
              Local dev mode — emails are syntax-validated only. Guest links stay in this browser.
            </span>
          </p>
        )}

        {registrationMode === "disabled" ? (
          <p className="ui-notice-subtle" role="status">
            <Info size={13} aria-hidden="true" />
            <span>
              Public account registration is disabled in this demo. Anonymous shortening remains
              available, or{" "}
              <a
                href="/login"
                onClick={(e) => {
                  e.preventDefault();
                  onNavigate("/login");
                }}
              >
                sign in
              </a>
              .
            </span>
          </p>
        ) : (
          <form onSubmit={handleSubmit} noValidate>
            {registrationMode === "invite_only" && (
              <p className="ui-notice-subtle" role="note">
                <Info size={13} aria-hidden="true" />
                <span>Invite-only mode: enter a valid invitation code to register.</span>
              </p>
            )}

            <Input
              id="register-email"
              type="email"
              label="Email Address"
              autoComplete="email"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              disabled={submitting}
              required
            />

            {registrationMode === "invite_only" && (
              <Input
                id="register-invite-code"
                type="text"
                label="Invitation Code"
                autoComplete="off"
                placeholder="Enter portfolio invitation code"
                value={inviteCode}
                onChange={(e) => setInviteCode(e.target.value)}
                disabled={submitting}
                required
              />
            )}

          <PasswordInput
            id="register-password"
            label="Password"
            autoComplete="new-password"
            minLength={MIN_PASSWORD_LENGTH}
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder={`Minimum ${MIN_PASSWORD_LENGTH} characters`}
            hint={`Use ${MIN_PASSWORD_LENGTH}–${MAX_PASSWORD_LENGTH} characters. Passphrases and password managers are supported.`}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            disabled={submitting}
            required
          />

          <PasswordInput
            id="register-confirm-password"
            label="Confirm Password"
            autoComplete="new-password"
            minLength={MIN_PASSWORD_LENGTH}
            maxLength={MAX_PASSWORD_LENGTH}
            placeholder="Re-enter your password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            disabled={submitting}
            required
          />

          <ul className="password-checklist" aria-label="Password requirements">
            {policyChecks.map((check) => (
              <li key={check.label} className={check.met ? "is-met" : ""}>
                <Check size={13} aria-hidden="true" />
                <span>{check.label}</span>
              </li>
            ))}
          </ul>

          <Button
            type="submit"
            variant="primary"
            size="lg"
            fullWidth
            className="submit-btn"
            disabled={submitting}
          >
            {submitting ? "Creating account..." : "Create Account"}
          </Button>

            {error && (
              <Alert variant="error" className="mt-4">
                {error}
              </Alert>
            )}
          </form>
        )}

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
      </Card>
    </section>
  );
}
