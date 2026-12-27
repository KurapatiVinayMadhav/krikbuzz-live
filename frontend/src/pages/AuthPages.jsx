import { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  Eye,
  EyeOff,
  LockKeyhole,
  MessageSquare,
  ShieldCheck,
  Target,
  Trophy,
  Zap,
} from 'lucide-react';
import Brand from '../components/Brand';
import { useAuth } from '../context/AuthContext';

function AuthShell({ title, subtitle, children, footer, sideTitle, sidePoints }) {
  return (
    <div className="auth-page">
      <div className="auth-shell">
        <aside className="auth-aside">
          <div className="auth-aside-top">
            <Brand />
            <Link to="/" className="auth-back">
              <ArrowLeft size={14} aria-hidden="true" /> Back to home
            </Link>
          </div>
          <div className="auth-aside-copy">
            <span className="eyebrow">
              <Zap size={13} aria-hidden="true" /> Fan zone
            </span>
            <h2>{sideTitle}</h2>
            <ul>
              {sidePoints.map(({ Icon, text }) => (
                <li key={text}>
                  <span className="auth-point-icon" aria-hidden="true">
                    <Icon size={16} />
                  </span>
                  {text}
                </li>
              ))}
            </ul>
          </div>
          <p className="auth-aside-note">
            Bengaluru Blazers vs Hyderabad Hawks · live demo match
          </p>
        </aside>

        <main className="auth-main">
          <div className="auth-card">
            <div className="auth-card-head">
              <h1>{title}</h1>
              <p>{subtitle}</p>
            </div>
            {children}
            <div className="auth-footer">{footer}</div>
          </div>
        </main>
      </div>
    </div>
  );
}

function PasswordField({ id, label, value, onChange, autoComplete, error, placeholder }) {
  const [show, setShow] = useState(false);
  return (
    <div className="field">
      <label htmlFor={id} className="field-label">
        {label}
      </label>
      <div className="password-wrap">
        <input
          id={id}
          type={show ? 'text' : 'password'}
          className="input"
          value={value}
          onChange={(event) => onChange(event.target.value)}
          autoComplete={autoComplete}
          placeholder={placeholder}
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-error` : undefined}
        />
        <button
          type="button"
          className="password-toggle"
          onClick={() => setShow((prev) => !prev)}
          aria-label={show ? 'Hide password' : 'Show password'}
          aria-pressed={show}
        >
          {show ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
        </button>
      </div>
      {error && (
        <p id={`${id}-error`} className="field-error">
          {error}
        </p>
      )}
    </div>
  );
}

const ASIDE_POINTS = [
  { Icon: Target, text: 'Predict the runs in each over before it starts' },
  { Icon: Trophy, text: 'Climb the live leaderboard as overs are scored' },
  { Icon: MessageSquare, text: 'Join the moderated fan chat room' },
];

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function LoginPage() {
  const { login, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = location.state?.from || '/match/demo';
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (isAuthenticated) navigate(from, { replace: true });
  }, [isAuthenticated, from, navigate]);

  const validate = () => {
    const next = {};
    if (!email.trim()) next.email = 'Enter your email address.';
    else if (!EMAIL_RE.test(email.trim())) next.email = 'Enter a valid email address.';
    if (!password) next.password = 'Enter your password.';
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setFormError(null);
    if (!validate()) return;
    setSubmitting(true);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (error) {
      setFormError(error?.message || 'Login failed. Please check your details and try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Welcome back"
      subtitle="Log in to predict overs, join the chat and track your points."
      sideTitle="The match is moving. Don't miss your next pick."
      sidePoints={ASIDE_POINTS}
      footer={
        <p>
          New to Krikbuzz?{' '}
          <Link to="/signup" state={{ from }} className="text-link">
            Create a fan account
          </Link>
        </p>
      }
    >
      <form className="auth-form" onSubmit={handleSubmit} noValidate>
        {formError && (
          <div className="form-alert" role="alert">
            {formError}
          </div>
        )}
        <div className="field">
          <label htmlFor="login-email" className="field-label">
            Email
          </label>
          <input
            id="login-email"
            type="email"
            className="input"
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
              if (errors.email) setErrors((prev) => ({ ...prev, email: undefined }));
            }}
            autoComplete="email"
            placeholder="you@example.com"
            aria-invalid={Boolean(errors.email)}
            aria-describedby={errors.email ? 'login-email-error' : undefined}
          />
          {errors.email && (
            <p id="login-email-error" className="field-error">
              {errors.email}
            </p>
          )}
        </div>
        <PasswordField
          id="login-password"
          label="Password"
          value={password}
          onChange={(value) => {
            setPassword(value);
            if (errors.password) setErrors((prev) => ({ ...prev, password: undefined }));
          }}
          autoComplete="current-password"
          error={errors.password}
          placeholder="Your password"
        />
        <button type="submit" className="btn btn-primary btn-block btn-lg" disabled={submitting}>
          {submitting ? 'Logging in…' : 'Log in'}
          {!submitting && <ArrowRight size={17} aria-hidden="true" />}
        </button>
        <p className="auth-fineprint">
          <ShieldCheck size={13} aria-hidden="true" /> Demo admin tools need a separate seeded
          admin account; fan accounts can never self-upgrade.
        </p>
      </form>
    </AuthShell>
  );
}

const SIGNUP_POINTS = [
  { Icon: Target, text: 'Free fan account — predict every over of the match' },
  { Icon: Trophy, text: 'Earn 10 points for an exact pick and 3 for close' },
  { Icon: MessageSquare, text: 'Chat with other fans in real time' },
];

export function SignupPage() {
  const { signup, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = location.state?.from || '/match/demo';
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (isAuthenticated) navigate(from, { replace: true });
  }, [isAuthenticated, from, navigate]);

  const validate = () => {
    const next = {};
    const trimmedName = name.trim();
    if (trimmedName.length < 2) next.name = 'Enter your name (at least 2 characters).';
    else if (trimmedName.length > 80) next.name = 'Name must be 80 characters or fewer.';
    if (!email.trim()) next.email = 'Enter your email address.';
    else if (!EMAIL_RE.test(email.trim())) next.email = 'Enter a valid email address.';
    if (password.length < 8) next.password = 'Password must be at least 8 characters.';
    else if (password.length > 72) next.password = 'Password must be 72 characters or fewer.';
    if (confirm !== password) next.confirm = 'Passwords do not match.';
    setErrors(next);
    return Object.keys(next).length === 0;
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setFormError(null);
    if (!validate()) return;
    setSubmitting(true);
    try {
      await signup({ name: name.trim(), email: email.trim(), password });
      navigate(from, { replace: true });
    } catch (error) {
      setFormError(error?.message || 'Sign up failed. Please try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthShell
      title="Join the fan zone"
      subtitle="Create your free account and start predicting in seconds."
      sideTitle="Turn every over into a game within the game."
      sidePoints={SIGNUP_POINTS}
      footer={
        <p>
          Already have an account?{' '}
          <Link to="/login" state={{ from }} className="text-link">
            Log in
          </Link>
        </p>
      }
    >
      <form className="auth-form" onSubmit={handleSubmit} noValidate>
        {formError && (
          <div className="form-alert" role="alert">
            {formError}
          </div>
        )}
        <div className="field">
          <label htmlFor="signup-name" className="field-label">
            Display name
          </label>
          <input
            id="signup-name"
            type="text"
            className="input"
            value={name}
            onChange={(event) => {
              setName(event.target.value);
              if (errors.name) setErrors((prev) => ({ ...prev, name: undefined }));
            }}
            autoComplete="name"
            placeholder="How fans will see you"
            maxLength={80}
            aria-invalid={Boolean(errors.name)}
            aria-describedby={errors.name ? 'signup-name-error' : undefined}
          />
          {errors.name && (
            <p id="signup-name-error" className="field-error">
              {errors.name}
            </p>
          )}
        </div>
        <div className="field">
          <label htmlFor="signup-email" className="field-label">
            Email
          </label>
          <input
            id="signup-email"
            type="email"
            className="input"
            value={email}
            onChange={(event) => {
              setEmail(event.target.value);
              if (errors.email) setErrors((prev) => ({ ...prev, email: undefined }));
            }}
            autoComplete="email"
            placeholder="you@example.com"
            aria-invalid={Boolean(errors.email)}
            aria-describedby={errors.email ? 'signup-email-error' : undefined}
          />
          {errors.email && (
            <p id="signup-email-error" className="field-error">
              {errors.email}
            </p>
          )}
        </div>
        <PasswordField
          id="signup-password"
          label="Password"
          value={password}
          onChange={(value) => {
            setPassword(value);
            if (errors.password) setErrors((prev) => ({ ...prev, password: undefined }));
          }}
          autoComplete="new-password"
          error={errors.password}
          placeholder="At least 8 characters"
        />
        <PasswordField
          id="signup-confirm"
          label="Confirm password"
          value={confirm}
          onChange={(value) => {
            setConfirm(value);
            if (errors.confirm) setErrors((prev) => ({ ...prev, confirm: undefined }));
          }}
          autoComplete="new-password"
          error={errors.confirm}
          placeholder="Repeat your password"
        />
        <button type="submit" className="btn btn-primary btn-block btn-lg" disabled={submitting}>
          {submitting ? 'Creating your account…' : 'Create fan account'}
          {!submitting && <ArrowRight size={17} aria-hidden="true" />}
        </button>
        <p className="auth-fineprint">
          <LockKeyhole size={13} aria-hidden="true" /> Fan accounts only. Passwords are hashed and
          never stored in plain text.
        </p>
      </form>
    </AuthShell>
  );
}
