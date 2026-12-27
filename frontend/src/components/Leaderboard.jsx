import { Trophy } from 'lucide-react';
import { cx, initials, ordinal } from '../utils/format';

const MEDALS = ['gold', 'silver', 'bronze'];

export default function Leaderboard({ leaderboard, currentUserId }) {
  const rows = Array.isArray(leaderboard) ? leaderboard : [];
  return (
    <section className="panel panel--leaderboard" aria-labelledby="leaderboard-title">
      <div className="panel-head">
        <div>
          <h2 className="panel-title" id="leaderboard-title">
            <span className="panel-icon" aria-hidden="true">
              <Trophy size={17} />
            </span>
            Leaderboard
          </h2>
          <p className="panel-sub">Live standings · updates as every over is scored.</p>
        </div>
        <span className="chip chip--neutral">{rows.length} {rows.length === 1 ? 'fan' : 'fans'}</span>
      </div>

      {rows.length === 0 ? (
        <div className="empty-state empty-state--compact">
          <span className="empty-icon" aria-hidden="true">
            <Trophy size={22} />
          </span>
          <h3>No predictions yet</h3>
          <p>Be the first on the board — predict the next over and claim the top spot.</p>
        </div>
      ) : (
        <ol className="lb-list">
          {rows.map((row) => {
            const rank = Number(row.rank) || 0;
            const isMe = currentUserId != null && String(row.user_id) === String(currentUserId);
            const medal = rank <= 3 ? MEDALS[rank - 1] : null;
            const points = row.total_points ?? row.points ?? 0;
            const count = row.predictions ?? row.predictions_count ?? 0;
            return (
              <li
                key={`${row.user_id}-${rank}`}
                className={cx('lb-row', isMe && 'is-me', medal && `lb-row--${medal}`)}
              >
                <span className={cx('lb-rank', medal && `lb-rank--${medal}`)} aria-label={`Rank ${rank}`}>
                  {rank}
                </span>
                <span className="avatar avatar--sm" style={{ '--avatar-hue': (rank * 67) % 360 }} aria-hidden="true">
                  {initials(row.name)}
                </span>
                <span className="lb-name">
                  <span className="lb-name-text">{row.name}</span>
                  {isMe && <span className="you-tag">You</span>}
                </span>
                <span className="lb-meta" title={`${count} predictions`}>
                  {count} {count === 1 ? 'pick' : 'picks'}
                </span>
                <span className="lb-points">
                  <b>{points}</b>
                  <small>pts</small>
                </span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
