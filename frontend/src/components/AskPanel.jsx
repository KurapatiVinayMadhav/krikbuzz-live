import { useEffect, useRef, useState } from 'react';
import { Bot, CornerDownLeft, Sparkles, User } from 'lucide-react';
import { api } from '../services/api';
import { cx } from '../utils/format';

const SUGGESTIONS = [
  'What is the current score?',
  'Who is the top scorer?',
  'Who has taken the most wickets?',
  'How many sixes have been hit?',
  'What is the run rate?',
  'How did the last over go?',
  'Which team is batting?',
];

const MIN_LENGTH = 2;
const MAX_LENGTH = 300;

function sourceTag(result) {
  if (result.source === 'llm') {
    return {
      tone: 'llm',
      label: 'AI answer',
      title: 'Paraphrased by the configured LLM, strictly from the verified match facts below.',
    };
  }
  if (result.source === 'deterministic_fallback' || result.source === 'fallback') {
    return {
      tone: 'fallback',
      label: 'Auto answer · fallback',
      title: 'No LLM answer was used, so this answer comes from the deterministic grounded fallback.',
    };
  }
  return {
    tone: 'refusal',
    label: 'Not answered · out of scope',
    title: 'This question is outside the stored match data. Ask AI only answers from verified match stats.',
  };
}

export default function AskPanel({ matchId }) {
  const [question, setQuestion] = useState('');
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(false);
  const busyRef = useRef(false);
  const endRef = useRef(null);

  useEffect(() => {
    if (entries.length > 0) {
      endRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }, [entries.length, loading]);

  const ask = async (raw) => {
    const text = String(raw ?? '').trim();
    if (busyRef.current) return;
    if (text.length < MIN_LENGTH) return;
    if (text.length > MAX_LENGTH) {
      setEntries((prev) => [
        ...prev,
        {
          id: `${Date.now()}-${Math.random()}`,
          question: text.slice(0, MAX_LENGTH),
          error: `Please keep questions under ${MAX_LENGTH} characters.`,
        },
      ]);
      return;
    }
    busyRef.current = true;
    setLoading(true);
    setQuestion('');
    const id = `${Date.now()}-${Math.random()}`;
    try {
      const result = await api.ask(matchId, text);
      setEntries((prev) => [
        ...prev.slice(-7),
        {
          id,
          question: text,
          answer: result?.answer || '',
          source: result?.source || 'fallback',
          grounded: Boolean(result?.grounded),
        },
      ]);
    } catch (error) {
      setEntries((prev) => [
        ...prev.slice(-7),
        { id, question: text, error: error?.message || 'The match assistant could not answer.' },
      ]);
    } finally {
      busyRef.current = false;
      setLoading(false);
    }
  };

  const handleSubmit = (event) => {
    event.preventDefault();
    ask(question);
  };

  return (
    <section className="panel panel--ask" aria-labelledby="ask-title">
      <div className="panel-head">
        <div>
          <h2 className="panel-title" id="ask-title">
            <span className="panel-icon" aria-hidden="true">
              <Bot size={17} />
            </span>
            Ask AI
          </h2>
          <p className="panel-sub">
            Grounded in stored match stats only. No predictions, no guessing, no outside facts.
          </p>
        </div>
      </div>

      {entries.length === 0 && !loading && (
        <div className="ask-intro">
          <p>
            Ask about the score, top scorer, wickets, sixes, run rate, the last over or who is
            batting. Every answer is computed from verified match data.
          </p>
        </div>
      )}

      <div className="ask-thread" aria-live="polite">
        {entries.map((entry) => {
          const tag = entry.error ? null : sourceTag(entry);
          return (
            <div key={entry.id} className="ask-exchange">
              <div className="ask-q">
                <span className="ask-avatar ask-avatar--user" aria-hidden="true">
                  <User size={13} />
                </span>
                <p>{entry.question}</p>
              </div>
              <div className={cx('ask-a', entry.error && 'ask-a--error')}>
                <span className="ask-avatar ask-avatar--bot" aria-hidden="true">
                  {tag?.tone === 'refusal' ? <Sparkles size={13} /> : <Bot size={13} />}
                </span>
                <div className="ask-a-body">
                  {entry.error ? (
                    <p role="alert">{entry.error}</p>
                  ) : (
                    <>
                      <p>{entry.answer}</p>
                      <span
                        className={cx('ai-tag', `ai-tag--${tag.tone}`)}
                        title={tag.title}
                      >
                        {tag.label}
                      </span>
                    </>
                  )}
                </div>
              </div>
            </div>
          );
        })}
        {loading && (
          <div className="ask-exchange">
            <div className="ask-a">
              <span className="ask-avatar ask-avatar--bot" aria-hidden="true">
                <Bot size={13} />
              </span>
              <div className="ask-a-body ask-a-body--thinking">
                <span className="typing-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                <span className="muted small">Checking the match data…</span>
              </div>
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <div className="ask-suggestions" aria-label="Suggested questions">
        {SUGGESTIONS.map((item) => (
          <button
            key={item}
            type="button"
            className="chip chip--suggestion"
            disabled={loading}
            onClick={() => ask(item)}
          >
            {item}
          </button>
        ))}
      </div>

      <form className="ask-form" onSubmit={handleSubmit} noValidate>
        <label htmlFor="ask-input" className="sr-only">
          Ask a question about the match
        </label>
        <div className="chat-input-wrap">
          <input
            id="ask-input"
            type="text"
            className="input chat-input"
            placeholder="Ask about this match…"
            value={question}
            maxLength={MAX_LENGTH}
            autoComplete="off"
            enterKeyHint="send"
            onChange={(event) => setQuestion(event.target.value)}
          />
          <button
            type="submit"
            className="btn btn-primary chat-send"
            disabled={loading || question.trim().length < MIN_LENGTH}
          >
            <CornerDownLeft size={15} aria-hidden="true" />
            <span>{loading ? 'Asking…' : 'Ask'}</span>
          </button>
        </div>
        <p className="ask-disclaimer">
          Answers use stored match statistics. An answer marked <b>Auto · fallback</b> was generated
          deterministically without an LLM.
        </p>
      </form>
    </section>
  );
}
