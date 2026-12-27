import { BarChart3, CircleDot, Shield, Target, Zap } from 'lucide-react';
import { cx, formatFixed, toneForSymbol } from '../utils/format';

function StatCard({ icon: Icon, label, children, empty }) {
  return (
    <div className="stat-card">
      <div className="stat-label">
        <Icon size={14} aria-hidden="true" />
        {label}
      </div>
      {empty ? <p className="stat-empty">Not enough data yet</p> : children}
    </div>
  );
}

export default function MatchStats({ match }) {
  if (!match) return null;
  const stats = match.stats || {};
  const topBatter = stats.top_batter;
  const topBowler = stats.top_bowler;
  const recentOvers = Array.isArray(stats.recent_overs) ? stats.recent_overs : [];

  return (
    <section className="stats" aria-labelledby="stats-title">
      <div className="panel-head">
        <div>
          <h2 className="panel-title" id="stats-title">
            <span className="panel-icon" aria-hidden="true">
              <BarChart3 size={17} />
            </span>
            Match stats
          </h2>
          <p className="panel-sub">Computed live from every persisted delivery this game.</p>
        </div>
      </div>

      <div className="stat-grid">
        <StatCard icon={Zap} label="Top scorer" empty={!topBatter}>
          {topBatter && (
            <>
              <div className="stat-main">
                {topBatter.name} <span className="stat-team">{topBatter.team}</span>
              </div>
              <div className="stat-figures">
                <b>{topBatter.runs}</b> ({topBatter.balls}b) · SR {formatFixed(topBatter.strike_rate, 1)} ·{' '}
                {topBatter.fours}×4 · {topBatter.sixes}×6
              </div>
            </>
          )}
        </StatCard>

        <StatCard icon={CircleDot} label="Top wicket-taker" empty={!topBowler}>
          {topBowler && (
            <>
              <div className="stat-main">
                {topBowler.name} <span className="stat-team">{topBowler.team}</span>
              </div>
              <div className="stat-figures">
                <b>
                  {topBowler.wickets}/{topBowler.runs_conceded}
                </b>{' '}
                in {topBowler.overs} ov · Econ {formatFixed(topBowler.economy)}
              </div>
            </>
          )}
        </StatCard>

        <StatCard icon={Shield} label="Boundaries & extras">
          <div className="stat-triple">
            <span>
              <b>{stats.fours ?? 0}</b>
              <small>fours</small>
            </span>
            <span>
              <b>{stats.sixes ?? 0}</b>
              <small>sixes</small>
            </span>
            <span>
              <b>{stats.extras ?? 0}</b>
              <small>extras</small>
            </span>
          </div>
        </StatCard>

        <StatCard icon={Target} label="Score context">
          <div className="stat-triple">
            <span>
              <b>{formatFixed(match.run_rate)}</b>
              <small>run rate</small>
            </span>
            <span>
              <b>{match.overs}</b>
              <small>overs</small>
            </span>
            <span>
              <b>
                {match.wickets}/{match.overs_per_innings}
              </b>
              <small>wkts / ov</small>
            </span>
          </div>
        </StatCard>
      </div>

      <div className="recent-overs">
        <h3 className="recent-overs-title">Recent overs</h3>
        {recentOvers.length === 0 ? (
          <p className="muted small">End-of-over summaries will appear as the game progresses.</p>
        ) : (
          <ul className="over-list">
            {recentOvers.map((over) => (
              <li
                key={`${over.over}-${over.runs}-${over.symbols.join('')}`}
                className={cx('over-row', over.in_progress && 'is-progress')}
              >
                <span className="over-label">
                  Over {over.over}
                  {over.in_progress && <em>live</em>}
                </span>
                <span className="over-balls">
                  {(over.symbols || []).map((symbol, index) => (
                    <span
                      key={`${symbol}-${index}`}
                      className={cx('ball-chip ball-chip--sm', `ball-chip--${toneForSymbol(symbol)}`)}
                    >
                      {symbol}
                    </span>
                  ))}
                </span>
                <span className="over-total">
                  <b>{over.runs}</b> runs{over.wickets > 0 ? ` · ${over.wickets} wkt` : ''}
                </span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
