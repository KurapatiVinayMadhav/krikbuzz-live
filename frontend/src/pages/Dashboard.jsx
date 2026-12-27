import { useCallback, useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import {
  Activity,
  AlertTriangle,
  Bot,
  MessageSquare,
  Radio,
  RefreshCw,
  Target,
  Trophy,
  Trophy as TrophyIcon,
  X,
  Zap,
} from 'lucide-react';
import Header from '../components/Header';
import Scoreboard from '../components/Scoreboard';
import CommentaryFeed from '../components/CommentaryFeed';
import MatchStats from '../components/MatchStats';
import PredictionsPanel from '../components/PredictionsPanel';
import Leaderboard from '../components/Leaderboard';
import ChatPanel from '../components/ChatPanel';
import AskPanel from '../components/AskPanel';
import { useAuth } from '../context/AuthContext';
import { useMatchSocket } from '../hooks/useMatchSocket';
import { cx } from '../utils/format';

const TABS = [
  { id: 'live', label: 'Live', Icon: Activity },
  { id: 'predictions', label: 'Predictions', Icon: Target },
  { id: 'leaderboard', label: 'Leaderboard', Icon: Trophy },
  { id: 'chat', label: 'Chat', Icon: MessageSquare },
  { id: 'ask', label: 'Ask AI', Icon: Bot },
];

function LoadingSkeleton() {
  return (
    <div className="dash-skeleton" aria-busy="true" aria-label="Loading live match">
      <div className="skeleton skeleton--score" />
      <div className="dash-skeleton-grid">
        <div className="skeleton skeleton--block" />
        <div className="dash-skeleton-side">
          <div className="skeleton skeleton--panel" />
          <div className="skeleton skeleton--panel" />
        </div>
      </div>
      <p className="muted small skeleton-note">Connecting to the live match centre…</p>
    </div>
  );
}

function ErrorState({ message, onRetry }) {
  return (
    <div className="error-state" role="alert">
      <span className="error-icon" aria-hidden="true">
        <AlertTriangle size={26} />
      </span>
      <h1>We could not load this match</h1>
      <p>{message || 'The match may not exist, or the server is temporarily unreachable.'}</p>
      <button type="button" className="btn btn-primary" onClick={onRetry}>
        <RefreshCw size={15} aria-hidden="true" />
        Try again
      </button>
    </div>
  );
}

export default function Dashboard() {
  const { matchId = 'demo' } = useParams();
  const { user, token } = useAuth();
  const [tab, setTab] = useState('live');
  const [toast, setToast] = useState(null);
  const [milestone, setMilestone] = useState(null);

  const handleLiveBall = useCallback((ball) => {
    if (!ball?.is_wicket) return;
    setToast({
      id: `${ball.seq}-${Date.now()}`,
      tone: 'wicket',
      title: 'Wicket!',
      text: `${ball.batter} ${ball.wicket_type || 'is out'} — ${ball.batting_team} ${ball.score}/${ball.wickets}`,
    });
  }, []);

  const {
    match,
    balls,
    commentary,
    leaderboard,
    chatMessages,
    connection,
    reconnectAttempt,
    initialLoading,
    error,
    predictionLock,
    lastMilestone,
    appendChatMessage,
  } = useMatchSocket(matchId, { onLiveBall: handleLiveBall });

  // Toasts disappear on their own; a newer event replaces the previous toast.
  useEffect(() => {
    if (!toast) return undefined;
    const timer = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(timer);
  }, [toast]);

  // Innings break / match complete banner.
  useEffect(() => {
    if (!lastMilestone) return undefined;
    setMilestone(lastMilestone);
    const timer = setTimeout(() => setMilestone(null), 9000);
    return () => clearTimeout(timer);
  }, [lastMilestone]);

  // "Predictions locked" feedback when an over begins.
  useEffect(() => {
    if (!predictionLock) return undefined;
    setToast({
      id: predictionLock.nonce,
      tone: 'info',
      title: 'Predictions locked',
      text: `Over ${predictionLock.over} (innings ${predictionLock.innings}) is under way.`,
    });
    return undefined;
  }, [predictionLock]);

  const state = milestone?.state;
  let milestoneTitle = '';
  let milestoneText = '';
  if (state && milestone?.reason === 'innings_break') {
    milestoneTitle = 'Innings break';
    const first = state.first_innings;
    milestoneText = first
      ? `${state.bowling_team} finished on ${first.runs}/${first.wickets} in ${first.overs} overs. ${state.batting_team} need ${state.target} to win.`
      : `${state.batting_team} need ${state.target} to win.`;
  } else if (state && milestone?.reason === 'match_complete') {
    milestoneTitle = 'Game complete';
    milestoneText = `${state.last_result || 'What a finish!'} A new game starts right now back at ${state.team_home} batting.`;
  }

  const handleRetry = () => window.location.reload();

  const tabPanelClass = (id) => cx('dash-tab-panel', `dash-tab-panel--${id}`, tab === id && 'is-mobile-active');
  const liveExtraClass = (extra = '') => cx('dash-live-extra', extra, tab === 'live' && 'is-mobile-active');

  return (
    <div className="dash">
      <Header match={match} connection={connection} reconnectAttempt={reconnectAttempt} />

      {milestone && (
        <div className="innings-banner" role="status" aria-live="polite">
          <TrophyIcon size={18} aria-hidden="true" />
          <div className="innings-banner-copy">
            <b>{milestoneTitle}</b>
            <span>{milestoneText}</span>
          </div>
          <button
            type="button"
            className="icon-btn"
            aria-label="Dismiss innings update"
            onClick={() => setMilestone(null)}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}

      <main className="dash-main container-wide">
        {initialLoading && !match ? (
          <LoadingSkeleton />
        ) : !match ? (
          <ErrorState message={error} onRetry={handleRetry} />
        ) : (
          <>
            <div className="dash-titlebar">
              <div>
                <span className="eyebrow">
                  <Radio size={13} aria-hidden="true" /> Match centre
                </span>
                <h1 className="dash-title">{match.name}</h1>
              </div>
              <div className="dash-title-meta">
                <span>{match.match_info}</span>
                <span className="muted">Match ID: {match.id}</span>
              </div>
            </div>

            {error && (
              <div className="dash-alert" role="alert">
                <AlertTriangle size={15} aria-hidden="true" />
                <span>{error}</span>
                {connection === 'reconnecting' && (
                  <span className="dash-alert-sub">Trying to reconnect automatically…</span>
                )}
              </div>
            )}

            <div className="dash-layout">
              <div className="dash-main-col">
                <Scoreboard match={match} balls={balls} />

                <div className={liveExtraClass()}>
                  <MatchStats match={match} />
                </div>

                <div className={liveExtraClass('dash-commentary-wrap')}>
                  <CommentaryFeed balls={balls} commentary={commentary} />
                </div>
              </div>

              <aside className="dash-side" aria-label="Fan zone">
                <div className={tabPanelClass('predictions')}>
                  <PredictionsPanel
                    matchId={matchId}
                    match={match}
                    token={token}
                    isAuthenticated={Boolean(user)}
                    lockEvent={predictionLock}
                  />
                </div>
                <div className={tabPanelClass('leaderboard')}>
                  <Leaderboard leaderboard={leaderboard} currentUserId={user?.id} />
                </div>
                <div className={tabPanelClass('chat')}>
                  <ChatPanel
                    matchId={matchId}
                    token={token}
                    isAuthenticated={Boolean(user)}
                    user={user}
                    messages={chatMessages}
                    onMessage={appendChatMessage}
                  />
                </div>
                <div className={tabPanelClass('ask')}>
                  <AskPanel matchId={matchId} />
                </div>
              </aside>
            </div>
          </>
        )}
      </main>

      <nav className="mobile-tabs" aria-label="Match sections" role="tablist">
        {TABS.map(({ id, label, Icon }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={cx('mobile-tab', tab === id && 'is-active')}
            onClick={() => {
              setTab(id);
              window.scrollTo({ top: 0, behavior: 'smooth' });
            }}
          >
            <Icon size={19} aria-hidden="true" />
            <span>{label}</span>
          </button>
        ))}
      </nav>

      <div className="toast-region" aria-live="assertive" aria-atomic="true">
        {toast && (
          <div className={cx('toast', `toast--${toast.tone}`)} role="status">
            <span className="toast-icon" aria-hidden="true">
              {toast.tone === 'wicket' ? <Zap size={16} /> : <Target size={16} />}
            </span>
            <div className="toast-copy">
              <b>{toast.title}</b>
              <span>{toast.text}</span>
            </div>
            <button
              type="button"
              className="icon-btn icon-btn--xs"
              aria-label="Dismiss notification"
              onClick={() => setToast(null)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
