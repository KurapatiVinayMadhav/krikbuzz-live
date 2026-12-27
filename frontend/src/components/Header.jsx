import { Link, useLocation, useNavigate } from 'react-router-dom';
import { LogIn, LogOut, UserPlus, Wifi, WifiOff } from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { cx, initials } from '../utils/format';
import Brand from './Brand';

const CONNECTION_COPY = {
  live: { label: 'Live', className: 'is-live', icon: Wifi },
  connecting: { label: 'Connecting…', className: 'is-pending', icon: Wifi },
  reconnecting: { label: 'Reconnecting…', className: 'is-pending', icon: WifiOff },
  offline: { label: 'Offline', className: 'is-down', icon: WifiOff },
  error: { label: 'Disconnected', className: 'is-down', icon: WifiOff },
};

export function ConnectionPill({ connection, attempt = 0 }) {
  const copy = CONNECTION_COPY[connection] || CONNECTION_COPY.connecting;
  const Icon = copy.icon;
  const label =
    connection === 'reconnecting' && attempt > 0 ? `Reconnecting (try ${attempt})…` : copy.label;
  return (
    <span
      className={cx('conn-pill', copy.className)}
      role="status"
      aria-live="polite"
      title={`Live connection status: ${copy.label}`}
    >
      {connection === 'live' ? (
        <span className="live-dot" aria-hidden="true" />
      ) : (
        <Icon size={13} aria-hidden="true" />
      )}
      <span className="conn-label">{label}</span>
    </span>
  );
}

export default function Header({ match, connection, reconnectAttempt = 0 }) {
  const { user, isAuthenticated, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const handleLogout = () => {
    logout();
    navigate('/', { replace: false });
  };

  return (
    <header className="topbar">
      <div className="topbar-inner container-wide">
        <div className="topbar-left">
          <Brand to="/" />
          {match && (
            <div className="topbar-match" title={`${match.team_home} vs ${match.team_away}`}>
              <span className="topbar-match-dot" aria-hidden="true" />
              <span className="topbar-match-text">
                {match.team_home} <span className="topbar-vs">vs</span> {match.team_away}
              </span>
            </div>
          )}
        </div>

        <div className="topbar-actions">
          {connection && <ConnectionPill connection={connection} attempt={reconnectAttempt} />}
          {isAuthenticated ? (
            <div className="user-chip" title={user.email}>
              <span className="avatar avatar--sm" aria-hidden="true">
                {initials(user.name)}
              </span>
              <span className="user-chip-name">{user.name}</span>
              <button type="button" className="btn btn-ghost btn-xs" onClick={handleLogout}>
                <LogOut size={14} aria-hidden="true" />
                <span>Log out</span>
              </button>
            </div>
          ) : (
            <div className="auth-actions">
              <Link to="/login" state={{ from: location.pathname }} className="btn btn-ghost btn-sm">
                <LogIn size={15} aria-hidden="true" />
                <span>Log in</span>
              </Link>
              <Link to="/signup" state={{ from: location.pathname }} className="btn btn-primary btn-sm">
                <UserPlus size={15} aria-hidden="true" />
                <span>Sign up</span>
              </Link>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
