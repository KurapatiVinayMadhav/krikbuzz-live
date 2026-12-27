import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  ArrowRight,
  BarChart3,
  Bot,
  CheckCircle2,
  MessageSquare,
  Radio,
  ShieldCheck,
  Target,
  Trophy,
  Wifi,
  Zap,
} from 'lucide-react';
import Header from '../components/Header';
import Brand from '../components/Brand';
import { api } from '../services/api';
import { formatFixed, initials } from '../utils/format';

const FEATURES = [
  {
    Icon: Radio,
    title: 'Ball-by-ball, genuinely live',
    text: 'A native WebSocket pushes every delivery the moment it is persisted, with automatic replay of anything you missed while offline.',
  },
  {
    Icon: Target,
    title: 'Predict the next over',
    text: 'Pick 0–5, 6–10 or 11+ runs before the over begins. Exact bucket scores 10, one bucket away scores 3. One locked pick per over.',
  },
  {
    Icon: Trophy,
    title: 'Realtime leaderboard',
    text: 'Points are awarded atomically when each over finishes, so the standings move the instant an over is scored — no double awards.',
  },
  {
    Icon: MessageSquare,
    title: 'Moderated fan chat',
    text: 'Join the room, capped at 5 messages every 10 seconds, with AI moderation that blocks abusive messages before they are stored.',
  },
  {
    Icon: Bot,
    title: 'Ask AI about the match',
    text: 'Ask about the score, top scorer, wickets, sixes, run rate or last over. Answers are grounded in stored stats and refuse future guesses.',
  },
  {
    Icon: BarChart3,
    title: 'Verified match stats',
    text: 'Top scorer, top wicket-taker, boundaries, extras and over-by-over summaries are all computed from persisted deliveries, never invented.',
  },
];

function LiveTeaser() {
  const [match, setMatch] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const data = await api.match('demo');
        if (!cancelled) {
          setMatch(data);
          setFailed(false);
        }
      } catch {
        if (!cancelled) setFailed(true);
      }
    };
    load();
    const timer = setInterval(load, 5000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, []);

  return (
    <div className="hero-card" aria-label="Live demo match preview">
      <div className="hero-card-glow" aria-hidden="true" />
      <div className="hero-card-top">
        <span className="chip chip--live">
          <span className="live-dot" aria-hidden="true" /> Live demo
        </span>
        <span className="hero-card-venue">{match?.venue || 'Krikbuzz Arena'}</span>
      </div>

      {match ? (
        <>
          <div className="hero-card-teams">
            <span>{match.team_home}</span>
            <em>vs</em>
            <span>{match.team_away}</span>
          </div>
          <div className="hero-card-score">
            <div>
              <small>{match.batting_team} batting</small>
              <div className="hero-score-line">
                <b>{match.score_display}</b>
                <span>
                  {match.overs}
                  <small> / {match.overs_per_innings} ov</small>
                </span>
              </div>
            </div>
            <div className="hero-card-innings">
              <span className="chip chip--neutral">
                {match.innings === 2 ? '2nd innings' : '1st innings'}
              </span>
              <span className="hero-rate">CRR {formatFixed(match.run_rate)}</span>
            </div>
          </div>
          <div className="hero-card-row">
            {match.striker ? (
              <span>
                <span className="avatar avatar--xs" aria-hidden="true">
                  {initials(match.striker.name)}
                </span>
                {match.striker.name} <b>{match.striker.runs}</b>({match.striker.balls})
              </span>
            ) : (
              <span className="muted">First ball coming up</span>
            )}
            {match.bowler && (
              <span className="muted">
                Bowling: {match.bowler.name} {match.bowler.wickets}/{match.bowler.runs_conceded}
              </span>
            )}
          </div>
          {match.chase && (
            <div className="hero-chase">
              <Zap size={14} aria-hidden="true" />
              {match.batting_team} need {match.chase.runs_needed} from {match.chase.balls_remaining}{' '}
              balls
            </div>
          )}
          <Link to="/match/demo" className="btn btn-primary btn-block hero-card-cta">
            Open the live match centre <ArrowRight size={16} aria-hidden="true" />
          </Link>
        </>
      ) : failed ? (
        <div className="hero-card-empty">
          <Wifi size={24} aria-hidden="true" />
          <p>The live demo is not reachable from this browser right now.</p>
          <Link to="/match/demo" className="btn btn-outline btn-sm">
            Try the match centre anyway
          </Link>
        </div>
      ) : (
        <div className="hero-card-empty" aria-busy="true">
          <span className="typing-dots" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          <p>Connecting to the live demo match…</p>
        </div>
      )}
    </div>
  );
}

export default function Landing() {
  const [liveCount, setLiveCount] = useState(null);
  useEffect(() => {
    let cancelled = false;
    api
      .matches()
      .then((rows) => {
        if (!cancelled) setLiveCount(Array.isArray(rows) ? rows.length : 0);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <div className="landing">
      <Header />
      <main>
        <section className="hero">
          <div className="hero-inner container-wide">
            <div className="hero-copy">
              <span className="eyebrow">
                <span className="live-dot" aria-hidden="true" />
                Real-time cricket match centre
                {liveCount != null && <span className="eyebrow-count">· {liveCount} live match</span>}
              </span>
              <h1>
                Every ball.
                <br />
                Every roar. <span className="hero-highlight">Live.</span>
              </h1>
              <p className="hero-lead">
                Follow a fictional T20 clash in real time with ball-by-ball commentary, over
                predictions, a live leaderboard, moderated fan chat and an AI you can actually
                trust — because every answer is grounded in the scorecard.
              </p>
              <div className="hero-actions">
                <Link to="/match/demo" className="btn btn-primary btn-lg">
                  <Activity size={18} aria-hidden="true" />
                  Watch the live match
                </Link>
                <Link to="/signup" className="btn btn-outline btn-lg">
                  Create a fan account
                </Link>
              </div>
              <ul className="hero-points">
                <li>
                  <CheckCircle2 size={15} aria-hidden="true" /> A new ball every 2.5 seconds
                </li>
                <li>
                  <CheckCircle2 size={15} aria-hidden="true" /> Free to play, no app install
                </li>
                <li>
                  <CheckCircle2 size={15} aria-hidden="true" /> Works great on mobile
                </li>
              </ul>
            </div>
            <div className="hero-visual">
              <LiveTeaser />
            </div>
          </div>
        </section>

        <section className="section container-wide" aria-labelledby="features-title">
          <div className="section-head">
            <span className="eyebrow">Built for match day</span>
            <h2 id="features-title">Everything a fan needs, in one live screen</h2>
            <p>
              No page refreshes, no stale scores. The scoreboard, commentary, predictions,
              leaderboard and chat all move together.
            </p>
          </div>
          <div className="feature-grid">
            {FEATURES.map(({ Icon, title, text }) => (
              <article key={title} className="feature-card">
                <span className="feature-icon" aria-hidden="true">
                  <Icon size={20} />
                </span>
                <h3>{title}</h3>
                <p>{text}</p>
              </article>
            ))}
          </div>
        </section>

        <section className="section section--tight container-wide" aria-labelledby="how-title">
          <div className="how-grid">
            <div className="how-copy">
              <span className="eyebrow">How it works</span>
              <h2 id="how-title">From first ball to final over in three steps</h2>
              <ol className="how-steps">
                <li>
                  <span className="how-num">1</span>
                  <div>
                    <h3>Create a fan account</h3>
                    <p>Sign up with an email and password. It takes a few seconds and stays free.</p>
                  </div>
                </li>
                <li>
                  <span className="how-num">2</span>
                  <div>
                    <h3>Predict each over before it starts</h3>
                    <p>
                      Pick a run bucket for the next over. Predictions lock automatically the moment
                      the over&apos;s first ball is bowled.
                    </p>
                  </div>
                </li>
                <li>
                  <span className="how-num">3</span>
                  <div>
                    <h3>Watch points and standings update live</h3>
                    <p>
                      Exact picks earn 10 points, adjacent picks earn 3. Chat with fans and ask the
                      match AI anything about the scorecard.
                    </p>
                  </div>
                </li>
              </ol>
            </div>
            <aside className="ai-note" aria-label="How AI is used, honestly">
              <span className="feature-icon feature-icon--amber" aria-hidden="true">
                <Bot size={20} />
              </span>
              <h3>AI, honestly</h3>
              <p>
                Commentary and Ask AI use an LLM (Groq or Gemini) when a provider key is
                configured. Without a key, both use a deterministic fallback generated from the
                delivery data and clearly labelled <b>Auto</b> or <b>fallback</b>.
              </p>
              <ul>
                <li>
                  <ShieldCheck size={15} aria-hidden="true" /> Official chat moderation is
                  rule-based and always on
                </li>
                <li>
                  <CheckCircle2 size={15} aria-hidden="true" /> Every stat is computed from stored
                  deliveries, never by an LLM
                </li>
                <li>
                  <CheckCircle2 size={15} aria-hidden="true" /> Ask AI refuses questions outside
                  the match data
                </li>
              </ul>
            </aside>
          </div>
        </section>

        <section className="section container-wide">
          <div className="cta-band">
            <div>
              <h2>The next ball is already on its way</h2>
              <p>Jump into the match centre and lock your first prediction.</p>
            </div>
            <Link to="/match/demo" className="btn btn-primary btn-lg">
              Enter match centre <ArrowRight size={18} aria-hidden="true" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="footer">
        <div className="container-wide footer-inner">
          <Brand />
          <p>
            Krikbuzz Live · a real-time cricket match centre. Teams, players and matches are
            fictional.
          </p>
        </div>
      </footer>
    </div>
  );
}
