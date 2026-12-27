import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { CheckCircle2, Clock3, Lock, Target, Trophy, XCircle } from 'lucide-react';
import { api, ApiError } from '../services/api';
import { cx, ordinal } from '../utils/format';

const BUCKETS = [
  { value: '0-5', label: '0–5', hint: 'Tight over' },
  { value: '6-10', label: '6–10', hint: 'Steady scoring' },
  { value: '11+', label: '11+', hint: 'Big over' },
];

const STATUS_META = {
  pending: { label: 'Pending', tone: 'pending', Icon: Clock3 },
  scored: { label: 'Scored', tone: 'scored', Icon: CheckCircle2 },
  void: { label: 'Void', tone: 'void', Icon: XCircle },
};

function StatusPill({ status }) {
  const meta = STATUS_META[status] || STATUS_META.pending;
  const Icon = meta.Icon;
  return (
    <span className={cx('status-pill', `status-pill--${meta.tone}`)}>
      <Icon size={12} aria-hidden="true" />
      {meta.label}
    </span>
  );
}

export default function PredictionsPanel({ matchId, match, token, isAuthenticated, lockEvent }) {
  const location = useLocation();
  const [mine, setMine] = useState({ predictions: [], points_total: 0 });
  const [loading, setLoading] = useState(false);
  const [fetchError, setFetchError] = useState(null);
  const [submitting, setSubmitting] = useState(null);
  const [formError, setFormError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const innings = match?.innings ?? null;
  const cycle = match?.cycle ?? null;
  const upcomingOver = match?.upcoming_over ?? null;
  const predictionsOpen = Boolean(match?.predictions_open);
  const lockNonce = lockEvent?.nonce ?? null;

  const loadMine = useCallback(async () => {
    if (!token) {
      setMine({ predictions: [], points_total: 0 });
      return;
    }
    setLoading(true);
    setFetchError(null);
    try {
      const data = await api.myPredictions(matchId, token);
      setMine({
        predictions: Array.isArray(data?.predictions) ? data.predictions : [],
        points_total: Number(data?.points_total) || 0,
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setFetchError('Your session expired. Log in again to see your predictions.');
      } else {
        setFetchError(error?.message || 'Could not load your predictions.');
      }
    } finally {
      setLoading(false);
    }
  }, [matchId, token]);

  useEffect(() => {
    loadMine();
  }, [loadMine, innings, cycle, upcomingOver, lockNonce, refreshTick]);

  useEffect(() => {
    if (!notice) return undefined;
    const timer = setTimeout(() => setNotice(null), 4500);
    return () => clearTimeout(timer);
  }, [notice]);

  const currentPick = mine.predictions.find(
    (row) => row.innings === innings && row.cycle === cycle && row.over === upcomingOver,
  );

  const cyclePredictions = mine.predictions
    .filter((row) => row.cycle === cycle && row.innings === innings)
    .sort((a, b) => b.over - a.over);

  const handlePick = async (bucket) => {
    if (submitting || currentPick || !predictionsOpen) return;
    setFormError(null);
    setNotice(null);
    setSubmitting(bucket);
    try {
      const result = await api.predict(
        matchId,
        { innings, over: upcomingOver, bucket },
        token,
      );
      const prediction = result?.prediction || result;
      setMine((previous) => {
        const exists = previous.predictions.some((row) => row.id === prediction.id);
        return {
          predictions: exists
            ? previous.predictions.map((row) => (row.id === prediction.id ? prediction : row))
            : [...previous.predictions, prediction],
          points_total: Number.isFinite(Number(result?.points_total))
            ? Number(result.points_total)
            : previous.points_total,
        };
      });
      setNotice(`Locked in: ${ordinal(upcomingOver)} over will score ${bucket} runs.`);
      setRefreshTick((tick) => tick + 1);
    } catch (error) {
      setFormError(error?.message || 'Could not save your prediction. Please try again.');
    } finally {
      setSubmitting(null);
    }
  };

  return (
    <section className="panel panel--predictions" aria-labelledby="predictions-title">
      <div className="panel-head">
        <div>
          <h2 className="panel-title" id="predictions-title">
            <span className="panel-icon" aria-hidden="true">
              <Target size={17} />
            </span>
            Predict the over
          </h2>
          <p className="panel-sub">
            How many runs will the <b>next over</b> produce? Extras count too.
          </p>
        </div>
        {isAuthenticated && (
          <div className="points-badge" title="Your total prediction points in this match">
            <Trophy size={13} aria-hidden="true" />
            <b>{mine.points_total}</b> pts
          </div>
        )}
      </div>

      {!isAuthenticated ? (
        <div className="predict-cta">
          <span className="predict-cta-icon" aria-hidden="true">
            <Lock size={20} />
          </span>
          <div>
            <h3>Log in to lock a prediction</h3>
            <p>One pick per over. Exact bucket earns 10 points, one bucket away earns 3.</p>
            <div className="predict-cta-actions">
              <Link
                to="/login"
                state={{ from: location.pathname }}
                className="btn btn-primary btn-sm"
              >
                Log in
              </Link>
              <Link
                to="/signup"
                state={{ from: location.pathname }}
                className="btn btn-outline btn-sm"
              >
                Create a fan account
              </Link>
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="predict-now">
            <div className="predict-now-head">
              <span className="predict-over">
                {match?.status === 'live' && upcomingOver != null ? (
                  <>
                    Next up: <b>{ordinal(upcomingOver)} over</b>
                    <span className="predict-innings"> · innings {innings}</span>
                  </>
                ) : (
                  'Waiting for the next over'
                )}
              </span>
              {!predictionsOpen && <span className="chip chip--locked">Locked</span>}
            </div>

            {predictionsOpen && upcomingOver != null ? (
              <div className="bucket-grid" role="group" aria-label="Choose runs for the next over">
                {BUCKETS.map((bucket) => {
                  const selected = currentPick?.bucket === bucket.value;
                  const dimmed = Boolean(currentPick) && !selected;
                  return (
                    <button
                      key={bucket.value}
                      type="button"
                      className={cx(
                        'bucket-btn',
                        selected && 'is-selected',
                        dimmed && 'is-dimmed',
                      )}
                      disabled={Boolean(currentPick) || Boolean(submitting) || !predictionsOpen}
                      aria-pressed={selected}
                      aria-label={`Predict ${bucket.value} runs in over ${upcomingOver}`}
                      onClick={() => handlePick(bucket.value)}
                    >
                      <span className="bucket-value">
                        {submitting === bucket.value ? '…' : bucket.label}
                      </span>
                      <span className="bucket-hint">{bucket.hint}</span>
                      {selected && (
                        <span className="bucket-check" aria-hidden="true">
                          <CheckCircle2 size={15} />
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            ) : (
              <p className="predict-wait">
                {match?.status === 'live'
                  ? 'Predictions for the next over open when this over finishes.'
                  : 'Predictions reopen when the next game starts.'}
              </p>
            )}

            {currentPick && (
              <p className="predict-locked-note">
                <Lock size={13} aria-hidden="true" />
                You picked <b>{currentPick.bucket}</b> runs for over {currentPick.over}. Locked in —
                good luck!
              </p>
            )}
          </div>

          <div className="predict-feedback" aria-live="polite">
            {notice && <p className="inline-note inline-note--ok">{notice}</p>}
            {formError && (
              <p className="inline-note inline-note--error" role="alert">
                {formError}
              </p>
            )}
          </div>

          <div className="scoring-legend">
            <span>
              <b>Exact</b> = 10 pts
            </span>
            <span>
              <b>Adjacent</b> = 3 pts
            </span>
            <span>
              <b>Other</b> = 0 pts
            </span>
          </div>

          <div className="my-picks">
            <div className="my-picks-head">
              <h3>Your picks this innings</h3>
              {loading && <span className="muted small">Refreshing…</span>}
            </div>
            {fetchError ? (
              <p className="inline-note inline-note--error" role="alert">
                {fetchError}
              </p>
            ) : cyclePredictions.length === 0 ? (
              <p className="muted small my-picks-empty">
                No picks yet for this innings. Your first one takes a second.
              </p>
            ) : (
              <ul className="pick-list">
                {cyclePredictions.slice(0, 6).map((pick) => (
                  <li key={pick.id} className="pick-row">
                    <span className="pick-over">Over {pick.over}</span>
                    <span className="pick-bucket">{pick.bucket}</span>
                    <StatusPill status={pick.status} />
                    <span className="pick-points">
                      {pick.status === 'scored' ? (
                        <>
                          {pick.actual_runs} runs · <b>+{pick.points_awarded}</b>
                        </>
                      ) : pick.status === 'void' ? (
                        'Innings ended early'
                      ) : (
                        '—'
                      )}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
