import { Flame, Target } from 'lucide-react';
import {
  cx,
  formatFixed,
  ordinal,
  symbolForBall,
  toneForSymbol,
} from '../utils/format';

function BatterRow({ player, striker }) {
  if (!player) return null;
  return (
    <div className={cx('sb-batter-row', striker && 'is-striker')}>
      <span className="sb-batter-name">
        <span className="sb-batter-name-text">{player.name}</span>
        {striker && (
          <span className="sb-on-strike" title="On strike" aria-label="on strike">
            *
          </span>
        )}
      </span>
      <span className="sb-num sb-num--strong">{player.runs}</span>
      <span className="sb-num">{player.balls}</span>
      <span className="sb-num sb-hide-sm">{player.fours}</span>
      <span className="sb-num sb-hide-sm">{player.sixes}</span>
      <span className="sb-num sb-num--sr">{formatFixed(player.strike_rate, 1)}</span>
    </div>
  );
}

export default function Scoreboard({ match, balls }) {
  if (!match) return null;

  const inningsLabel = match.innings === 2 ? '2nd innings' : '1st innings';
  const overBalls = match.over_has_delivery
    ? balls.filter(
        (ball) =>
          ball.cycle === match.cycle &&
          ball.innings === match.innings &&
          ball.over === match.current_over,
      )
    : [];
  const overRuns = overBalls.reduce((sum, ball) => sum + (Number(ball.runs) || 0), 0);
  const chase = match.chase;
  const requiredRate =
    chase && chase.balls_remaining > 0 ? (chase.runs_needed * 6) / chase.balls_remaining : null;
  const bowler = match.bowler;
  const batters = [match.striker, match.non_striker].filter(Boolean);

  return (
    <section className="scoreboard" aria-label="Live scoreboard">
      <div className="sb-decor" aria-hidden="true" />
      <div className="sb-head">
        <div className="sb-badges">
          <span className="chip chip--live">
            <span className="live-dot" aria-hidden="true" />
            Live
          </span>
          <span className="chip chip--neutral">{inningsLabel}</span>
          {match.cycle > 1 && <span className="chip chip--neutral">Game {match.cycle}</span>}
          {chase && (
            <span className="chip chip--amber">
              <Target size={12} aria-hidden="true" />
              Chasing {chase.target}
            </span>
          )}
        </div>
        <span className="sb-venue">{match.venue}</span>
      </div>

      <div className="sb-main">
        <div className="sb-score-block">
          <div className="sb-batting-team">
            {match.batting_team} <span>batting</span>
          </div>
          <div className="sb-score" aria-live="polite" aria-atomic="true">
            <span className="sb-score-runs">{match.score_display}</span>
            <span className="sb-score-overs">
              {match.overs}
              <span className="sb-score-overs-total"> / {match.overs_per_innings} ov</span>
            </span>
          </div>
          <div className="sb-meta">
            <span className="sb-meta-item">
              CRR <b>{formatFixed(match.run_rate)}</b>
            </span>
            {chase && (
              <span className="sb-meta-item sb-meta-item--strong">
                Need <b>{chase.runs_needed}</b> from <b>{chase.balls_remaining}</b> balls
              </span>
            )}
            {chase && requiredRate != null && (
              <span className="sb-meta-item">
                RRR <b>{formatFixed(requiredRate)}</b>
              </span>
            )}
          </div>
        </div>

        <div className="sb-context">
          <div className="sb-versus">
            <span>{match.team_home}</span>
            <em>vs</em>
            <span>{match.team_away}</span>
          </div>
          {match.first_innings && (
            <p className="sb-context-line">
              1st innings: <b>{match.first_innings.runs}/{match.first_innings.wickets}</b> in{' '}
              {match.first_innings.overs} overs
            </p>
          )}
          {match.last_result && (
            <p className="sb-context-line sb-context-line--result">
              <Flame size={13} aria-hidden="true" /> Last game: {match.last_result}
            </p>
          )}
          {match.predictions_open && match.upcoming_over != null && (
            <p className="sb-context-line sb-context-line--next">
              {ordinal(match.upcoming_over)} over open for predictions · locks when it starts
            </p>
          )}
        </div>
      </div>

      <div className="sb-grid">
        <div className="sb-card">
          <div className="sb-card-title">At the crease</div>
          <div className="sb-batter-row sb-batter-row--head" aria-hidden="true">
            <span>Batter</span>
            <span>R</span>
            <span>B</span>
            <span className="sb-hide-sm">4s</span>
            <span className="sb-hide-sm">6s</span>
            <span>SR</span>
          </div>
          {batters.length > 0 ? (
            batters.map((player, index) => (
              <BatterRow key={player.id} player={player} striker={index === 0} />
            ))
          ) : (
            <p className="muted sb-empty-line">Batters will appear at the first ball.</p>
          )}
        </div>

        <div className="sb-card sb-card--bowler">
          <div className="sb-card-title">Bowling</div>
          {bowler ? (
            <>
              <div className="sb-bowler-name">{bowler.name}</div>
              <div className="sb-bowler-figures">
                <span>
                  <b>{bowler.wickets}</b> wkt
                </span>
                <span>
                  <b>{bowler.runs_conceded}</b> runs
                </span>
                <span>
                  <b>{bowler.overs}</b> ov
                </span>
                <span>
                  Econ <b>{formatFixed(bowler.economy)}</b>
                </span>
              </div>
            </>
          ) : (
            <p className="muted sb-empty-line">Bowler will be announced shortly.</p>
          )}
        </div>
      </div>

      <div className="sb-over-strip" aria-label="This over">
        <span className="sb-over-label">This over</span>
        {overBalls.length > 0 ? (
          <div className="ball-row">
            {overBalls.map((ball) => {
              const symbol = symbolForBall(ball);
              return (
                <span
                  key={ball.seq}
                  className={cx('ball-chip', `ball-chip--${toneForSymbol(symbol)}`)}
                  title={`Ball ${ball.ball}: ${ball.batter} — ${ball.runs} run${ball.runs === 1 ? '' : 's'}${
                    ball.is_wicket ? ' (wicket)' : ''
                  }`}
                >
                  {symbol}
                </span>
              );
            })}
          </div>
        ) : (
          <span className="sb-over-empty">Yet to bowl</span>
        )}
        {overBalls.length > 0 && (
          <span className="sb-over-total">
            {overRuns} run{overRuns === 1 ? '' : 's'} in over {match.current_over}
          </span>
        )}
      </div>
    </section>
  );
}
