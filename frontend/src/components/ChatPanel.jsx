import { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { MessageSquare, Send, ShieldCheck } from 'lucide-react';
import { api } from '../services/api';
import { cx, formatClock, initials } from '../utils/format';

const MAX_LENGTH = 280;

export default function ChatPanel({
  matchId,
  token,
  isAuthenticated,
  user,
  messages,
  onMessage,
}) {
  const location = useLocation();
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const listRef = useRef(null);

  const list = Array.isArray(messages) ? messages : [];

  useEffect(() => {
    const node = listRef.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [list.length]);

  const handleSubmit = async (event) => {
    event.preventDefault();
    const trimmed = text.trim();
    if (!trimmed) {
      setError('Write a message first.');
      return;
    }
    if (trimmed.length > MAX_LENGTH) {
      setError(`Keep it under ${MAX_LENGTH} characters.`);
      return;
    }
    setSending(true);
    setError(null);
    try {
      const result = await api.sendChat(matchId, trimmed, token);
      const message = result?.message || result;
      onMessage?.(message);
      setText('');
    } catch (err) {
      setError(err?.message || 'Message could not be sent. Please try again.');
    } finally {
      setSending(false);
    }
  };

  const remaining = MAX_LENGTH - text.length;

  return (
    <section className="panel panel--chat" aria-labelledby="chat-title">
      <div className="panel-head">
        <div>
          <h2 className="panel-title" id="chat-title">
            <span className="panel-icon" aria-hidden="true">
              <MessageSquare size={17} />
            </span>
            Fan chat
          </h2>
          <p className="panel-sub">Live room · AI-moderated · max 5 messages every 10 seconds.</p>
        </div>
        <span className="chip chip--neutral chat-safe-chip">
          <ShieldCheck size={12} aria-hidden="true" /> Moderated
        </span>
      </div>

      <div className="chat-scroll" ref={listRef} tabIndex={0} aria-label="Chat messages">
        {list.length === 0 ? (
          <div className="empty-state empty-state--compact">
            <span className="empty-icon" aria-hidden="true">
              <MessageSquare size={22} />
            </span>
            <h3>The room is quiet</h3>
            <p>Start the conversation — cheer a boundary or share your read on the match.</p>
          </div>
        ) : (
          <ul className="chat-list">
            {list.map((message) => {
              const mine = user?.id != null && String(message.user_id) === String(user.id);
              return (
                <li key={message.id} className={cx('chat-item', mine && 'is-mine')}>
                  <span className="avatar avatar--xs" aria-hidden="true">
                    {initials(message.user_name)}
                  </span>
                  <div className="chat-bubble">
                    <div className="chat-meta">
                      <span className="chat-author">{mine ? 'You' : message.user_name}</span>
                      <span className="chat-time">{formatClock(message.created_at)}</span>
                    </div>
                    <p className="chat-text">{message.text}</p>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {isAuthenticated ? (
        <form className="chat-form" onSubmit={handleSubmit} noValidate>
          <label htmlFor="chat-input" className="sr-only">
            Write a chat message
          </label>
          <div className="chat-input-wrap">
            <input
              id="chat-input"
              type="text"
              className="input chat-input"
              placeholder="Say something to the room…"
              value={text}
              maxLength={MAX_LENGTH}
              autoComplete="off"
              enterKeyHint="send"
              onChange={(event) => {
                setText(event.target.value);
                if (error) setError(null);
              }}
              aria-invalid={Boolean(error)}
              aria-describedby="chat-help"
            />
            <button
              type="submit"
              className="btn btn-primary chat-send"
              disabled={sending || !text.trim()}
              aria-label="Send message"
            >
              <Send size={16} aria-hidden="true" />
              <span>{sending ? 'Sending…' : 'Send'}</span>
            </button>
          </div>
          <div className="chat-foot">
            <span id="chat-help" className={cx('chat-count', remaining < 20 && 'is-low')}>
              {remaining} characters left
            </span>
            {error && (
              <span className="chat-error" role="alert">
                {error}
              </span>
            )}
          </div>
        </form>
      ) : (
        <div className="chat-login">
          <p>Log in to join the fan chat.</p>
          <Link to="/login" state={{ from: location.pathname }} className="btn btn-primary btn-sm">
            Log in to chat
          </Link>
        </div>
      )}
    </section>
  );
}
