import { useCallback, useEffect, useRef, useState } from 'react';
import { api, buildWsUrl } from '../services/api';

/**
 * useMatchSocket - the single real-time source of truth for a match page.
 *
 * Responsibilities:
 *  - Opens a native WebSocket to /ws?matchId=...&since=<last processed seq>.
 *  - Persists the last processed ball seq in localStorage (per match) so a
 *    reload or reconnect only asks the server for what was missed.
 *  - Uses the server's sync -> replay -> buffered -> live hand-off as-is; the
 *    client simply merges by seq (idempotent, ordered) and attaches separate
 *    commentary events to their ball.
 *  - Detects a gap in ball seq (e.g. a missed broadcast) and backfills it from
 *    GET /api/matches/:id/balls?since=<last seq>.
 *  - Reconnects with exponential backoff + jitter and resets backoff on sync.
 *  - Reconciles a server/database reset: if the server's last_seq is lower than
 *    the locally stored seq, local state is discarded and refetched.
 */

const MAX_BALLS = 600;
const MAX_COMMENTARY = 600;
const MAX_CHAT = 250;
const BASE_RECONNECT_MS = 500;
const MAX_RECONNECT_MS = 10000;
const PING_INTERVAL_MS = 25000;

function seqStorageKey(matchId) {
  return `krikbuzz.lastSeq.${matchId}`;
}

function readStoredSeq(matchId) {
  try {
    const raw = window.localStorage.getItem(seqStorageKey(matchId));
    const value = Number.parseInt(raw ?? '0', 10);
    return Number.isFinite(value) && value > 0 ? value : 0;
  } catch {
    return 0;
  }
}

function persistSeq(matchId, seq) {
  try {
    window.localStorage.setItem(seqStorageKey(matchId), String(Math.max(0, Number(seq) || 0)));
  } catch {
    /* storage can be unavailable in private mode; reconnect still works via sync */
  }
}

function mergeBall(existing, incoming) {
  if (!existing) return incoming;
  const merged = { ...existing, ...incoming };
  // Replay/REST payloads may carry commentary: null while our local copy is
  // already up to date. Never downgrade known commentary back to null.
  if (incoming.commentary == null && existing.commentary != null) {
    merged.commentary = existing.commentary;
    merged.commentary_source = existing.commentary_source;
    merged.commentary_status = existing.commentary_status;
  }
  return merged;
}

function mergeBallLists(previous, incomingList) {
  if (!incomingList || incomingList.length === 0) return previous;
  const bySeq = new Map(previous.map((ball) => [ball.seq, ball]));
  for (const incoming of incomingList) {
    if (!incoming || !Number.isFinite(Number(incoming.seq))) continue;
    const key = Number(incoming.seq);
    bySeq.set(key, mergeBall(bySeq.get(key), incoming));
  }
  const merged = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
  return merged.length > MAX_BALLS ? merged.slice(merged.length - MAX_BALLS) : merged;
}

function commentaryPatchFromBall(ball) {
  if (!ball || !ball.commentary) return null;
  return {
    text: ball.commentary,
    source: ball.commentary_source || 'fallback',
    status: ball.commentary_status || (ball.commentary_source === 'llm' ? 'ok' : 'fallback'),
  };
}

function mergeCommentary(previous, patches) {
  if (!patches) return previous;
  let changed = false;
  const next = { ...previous };
  for (const [key, patch] of Object.entries(patches)) {
    const existing = next[key];
    if (!existing || existing.text !== patch.text || existing.source !== patch.source) {
      next[key] = patch;
      changed = true;
    }
  }
  if (!changed) return previous;
  const keys = Object.keys(next);
  if (keys.length > MAX_COMMENTARY) {
    keys
      .map(Number)
      .sort((a, b) => a - b)
      .slice(0, keys.length - MAX_COMMENTARY)
      .forEach((seq) => delete next[seq]);
  }
  return next;
}

function commentaryPatchesFromBalls(balls) {
  let patches = null;
  for (const ball of balls) {
    const patch = commentaryPatchFromBall(ball);
    if (patch) {
      if (!patches) patches = {};
      patches[ball.seq] = patch;
    }
  }
  return patches;
}

function mergeChatList(previous, incomingList) {
  if (!incomingList || incomingList.length === 0) return previous;
  const byId = new Map(previous.map((message) => [message.id, message]));
  for (const message of incomingList) {
    if (message && message.id != null) byId.set(message.id, message);
  }
  const merged = Array.from(byId.values()).sort((a, b) => a.id - b.id);
  return merged.length > MAX_CHAT ? merged.slice(merged.length - MAX_CHAT) : merged;
}

export function useMatchSocket(matchId, { onLiveBall } = {}) {
  const [match, setMatch] = useState(null);
  const [balls, setBalls] = useState([]);
  const [commentary, setCommentary] = useState({});
  const [leaderboard, setLeaderboard] = useState([]);
  const [chatMessages, setChatMessages] = useState([]);
  const [connection, setConnection] = useState('connecting');
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [initialLoading, setInitialLoading] = useState(true);
  const [error, setError] = useState(null);
  const [predictionLock, setPredictionLock] = useState(null);
  const [lastMilestone, setLastMilestone] = useState(null);

  const wsRef = useRef(null);
  const lastSeqRef = useRef(0);
  const highWaterRef = useRef(0);
  const gapRecoveryRef = useRef(false);
  const onLiveBallRef = useRef(onLiveBall);
  onLiveBallRef.current = onLiveBall;

  const appendChatMessage = useCallback((message) => {
    if (!message || message.id == null) return;
    setChatMessages((previous) => mergeChatList(previous, [message]));
  }, []);

  useEffect(() => {
    if (!matchId) return undefined;

    let disposed = false;
    const abort = new AbortController();
    let socket = null;
    let reconnectTimer = null;
    let pingTimer = null;
    let attempts = 0;

    lastSeqRef.current = readStoredSeq(matchId);
    highWaterRef.current = 0;
    gapRecoveryRef.current = false;

    setMatch(null);
    setBalls([]);
    setCommentary({});
    setLeaderboard([]);
    setChatMessages([]);
    setPredictionLock(null);
    setLastMilestone(null);
    setError(null);
    setReconnectAttempt(0);
    setInitialLoading(true);
    setConnection(navigator.onLine === false ? 'offline' : 'connecting');

    // ------------------------------------------------------------------
    // State helpers
    // ------------------------------------------------------------------
    const bumpSeq = (seq) => {
      const value = Number(seq);
      if (!Number.isFinite(value)) return;
      if (value > lastSeqRef.current) {
        lastSeqRef.current = value;
        persistSeq(matchId, value);
      }
    };

    const applyMatchState = (state, { force = false } = {}) => {
      if (!state) return;
      setMatch((previous) => {
        if (force || !previous) return state;
        return (state.last_seq ?? 0) >= (previous.last_seq ?? 0) ? state : previous;
      });
    };

    // ------------------------------------------------------------------
    // REST loaders (initial hydrate + gap recovery + reset recovery)
    // ------------------------------------------------------------------
    const loadMatch = async () => {
      try {
        const state = await api.match(matchId, { signal: abort.signal });
        if (disposed) return;
        applyMatchState(state);
        setError(null);
      } catch (err) {
        if (disposed || err?.name === 'AbortError') return;
        setError(err?.message || 'Unable to load this match.');
      } finally {
        if (!disposed) setInitialLoading(false);
      }
    };

    const loadSideData = async () => {
      try {
        const [board, history] = await Promise.all([
          api.leaderboard(matchId, { signal: abort.signal }),
          api.chatHistory(matchId, 50, { signal: abort.signal }),
        ]);
        if (disposed) return;
        setLeaderboard(Array.isArray(board) ? board : []);
        setChatMessages((previous) => mergeChatList(previous, history?.messages || []));
      } catch {
        /* Side panels degrade quietly; the live socket keeps them updated. */
      }
    };

    const loadHistory = async () => {
      try {
        const data = await api.balls(matchId, 0, { signal: abort.signal });
        if (disposed) return;
        const history = Array.isArray(data?.balls) ? data.balls : [];
        setBalls((previous) => mergeBallLists(previous, history));
        const patches = commentaryPatchesFromBalls(history);
        if (patches) setCommentary((previous) => mergeCommentary(previous, patches));
        const maxSeq = history.reduce((max, ball) => Math.max(max, Number(ball.seq) || 0), 0);
        bumpSeq(maxSeq);
      } catch {
        /* the WebSocket replay is the primary transport; this is a backfill */
      }
    };

    const recoverGap = async (fromSeq) => {
      if (gapRecoveryRef.current || disposed) return;
      gapRecoveryRef.current = true;
      try {
        const data = await api.balls(matchId, fromSeq, { signal: abort.signal });
        if (disposed) return;
        const missing = Array.isArray(data?.balls) ? data.balls : [];
        if (missing.length === 0) return;
        setBalls((previous) => mergeBallLists(previous, missing));
        const patches = commentaryPatchesFromBalls(missing);
        if (patches) setCommentary((previous) => mergeCommentary(previous, patches));
        const maxSeq = missing.reduce((max, ball) => Math.max(max, Number(ball.seq) || 0), 0);
        bumpSeq(maxSeq);
      } catch {
        /* keep going: replay on the next reconnect will fill the gap */
      } finally {
        gapRecoveryRef.current = false;
      }
    };

    // ------------------------------------------------------------------
    // WebSocket message handling
    // ------------------------------------------------------------------
    const handleBall = (ball, activeSocket) => {
      const seq = Number(ball?.seq);
      if (!Number.isFinite(seq)) return;
      const previous = lastSeqRef.current;
      const isLiveAfterSync = seq > highWaterRef.current;

      setBalls((previousBalls) => mergeBallLists(previousBalls, [ball]));
      const patch = commentaryPatchFromBall(ball);
      if (patch) setCommentary((previousMap) => mergeCommentary(previousMap, { [seq]: patch }));

      // Gap recovery: if seq jumped ahead, backfill the missing deliveries.
      if (seq > previous + 1) recoverGap(previous);
      bumpSeq(seq);

      if (isLiveAfterSync && wsRef.current === activeSocket) {
        onLiveBallRef.current?.(ball);
      }
    };

    const handleMessage = (message, activeSocket) => {
      if (!message || typeof message !== 'object') return;
      switch (message.type) {
        case 'sync': {
          clearTimeout(reconnectTimer);
          reconnectTimer = null;
          attempts = 0;
          setReconnectAttempt(0);
          setConnection('live');
          setInitialLoading(false);
          highWaterRef.current = Number(message.high_water) || 0;

          const serverLastSeq = Number.isFinite(Number(message.server_last_seq))
            ? Number(message.server_last_seq)
            : highWaterRef.current;

          if (serverLastSeq < lastSeqRef.current) {
            // The database was reset/reseeded since we last connected: drop the
            // stale local feed and reload history from seq 0. The server only
            // replays balls with seq > since, so the full history comes from REST.
            lastSeqRef.current = serverLastSeq;
            persistSeq(matchId, serverLastSeq);
            setBalls([]);
            setCommentary({});
            applyMatchState(message.state, { force: true });
            setError(null);
            if (!disposed) {
              loadHistory();
              loadSideData();
            }
          } else {
            applyMatchState(message.state);
            setError(null);
          }
          startPing(activeSocket);
          break;
        }
        case 'ball':
          handleBall(message, activeSocket);
          break;
        case 'commentary': {
          const seq = Number(message.seq);
          if (!Number.isFinite(seq) || !message.commentary) break;
          const patch = {
            text: message.commentary,
            source: message.source || 'fallback',
            status: message.status || message.commentary_status || (message.source === 'llm' ? 'ok' : 'fallback'),
          };
          setCommentary((previousMap) => mergeCommentary(previousMap, { [seq]: patch }));
          break;
        }
        case 'match_status':
          applyMatchState(message.state);
          if (message.reason === 'innings_break' || message.reason === 'match_complete') {
            setLastMilestone({
              reason: message.reason,
              state: message.state,
              nonce: Date.now() + Math.random(),
            });
          }
          break;
        case 'leaderboard':
          if (Array.isArray(message.leaderboard)) setLeaderboard(message.leaderboard);
          break;
        case 'chat':
          appendChatMessage(message.message);
          break;
        case 'prediction_locked':
          setPredictionLock({ ...message, nonce: Date.now() + Math.random() });
          break;
        case 'error':
          setError(message.detail || 'The live connection reported an error.');
          setInitialLoading(false);
          break;
        case 'pong':
        default:
          break;
      }
    };

    // ------------------------------------------------------------------
    // Connection lifecycle
    // ------------------------------------------------------------------
    function stopPing() {
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
    }

    function startPing(activeSocket) {
      stopPing();
      pingTimer = setInterval(() => {
        if (activeSocket.readyState === WebSocket.OPEN) {
          try {
            activeSocket.send('ping');
          } catch {
            /* close handler will reconnect */
          }
        }
      }, PING_INTERVAL_MS);
    }

    function scheduleReconnect() {
      if (disposed) return;
      attempts += 1;
      setReconnectAttempt(attempts);
      setConnection(navigator.onLine === false ? 'offline' : 'reconnecting');
      const exponential = Math.min(MAX_RECONNECT_MS, BASE_RECONNECT_MS * 2 ** Math.min(attempts - 1, 16));
      const delay = Math.round(exponential * (0.8 + Math.random() * 0.4));
      clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        if (!disposed) connect();
      }, delay);
    }

    function connect() {
      if (disposed) return;
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
      stopPing();
      if (socket) {
        socket.onopen = null;
        socket.onmessage = null;
        socket.onclose = null;
        socket.onerror = null;
        try {
          socket.close();
        } catch {
          /* already closed */
        }
      }

      let nextSocket;
      try {
        nextSocket = new WebSocket(buildWsUrl(matchId, lastSeqRef.current));
      } catch {
        scheduleReconnect();
        return;
      }
      socket = nextSocket;
      wsRef.current = nextSocket;

      nextSocket.onmessage = (event) => {
        if (wsRef.current !== nextSocket) return;
        let message;
        try {
          message = JSON.parse(event.data);
        } catch {
          return;
        }
        handleMessage(message, nextSocket);
      };

      nextSocket.onclose = (event) => {
        if (wsRef.current !== nextSocket) return;
        wsRef.current = null;
        stopPing();
        if (disposed) return;

        if (event.code === 4404) {
          setError('Match not found.');
          setInitialLoading(false);
          setConnection('error');
          return; // invalid match: do not hammer the server with reconnects
        }
        if (event.code === 1008) {
          setError('The live connection was closed because the request was invalid.');
          setInitialLoading(false);
          setConnection('error');
          return;
        }
        scheduleReconnect();
      };

      nextSocket.onerror = () => {
        // Browsers follow an error with close; closing explicitly speeds it up.
        try {
          nextSocket.close();
        } catch {
          /* ignore */
        }
      };
    }

    const handleOnline = () => {
      if (disposed) return;
      attempts = 0;
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
      setReconnectAttempt(0);
      connect();
    };

    const handleOffline = () => {
      if (disposed) return;
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
      stopPing();
      if (socket) {
        const dying = socket;
        socket = null;
        wsRef.current = null;
        dying.onclose = null;
        try {
          dying.close();
        } catch {
          /* ignore */
        }
      }
      setConnection('offline');
    };

    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);

    // Initial hydrate + open live connection in parallel.
    loadMatch();
    loadSideData();
    loadHistory();
    connect();

    return () => {
      disposed = true;
      abort.abort();
      clearTimeout(reconnectTimer);
      stopPing();
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
      if (socket) {
        const dying = socket;
        socket = null;
        if (wsRef.current === dying) wsRef.current = null;
        dying.onopen = null;
        dying.onmessage = null;
        dying.onclose = null;
        dying.onerror = null;
        try {
          dying.close();
        } catch {
          /* ignore */
        }
      }
    };
  }, [matchId, appendChatMessage]);

  return {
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
  };
}
