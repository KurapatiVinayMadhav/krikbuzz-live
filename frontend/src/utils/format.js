/** Small presentation helpers shared by components. */

export function cx(...values) {
  return values.filter(Boolean).join(' ');
}

export function initials(name) {
  const parts = String(name || '?').trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return '?';
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}

export function hueForName(name) {
  let hash = 0;
  const text = String(name || '');
  for (let i = 0; i < text.length; i += 1) {
    hash = (hash * 31 + text.charCodeAt(i)) % 360;
  }
  return hash;
}

export function formatFixed(value, digits = 2) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '0.00';
  return number.toFixed(digits);
}

export function formatClock(iso) {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export function ordinal(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '';
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`;
  switch (n % 10) {
    case 1:
      return `${n}st`;
    case 2:
      return `${n}nd`;
    case 3:
      return `${n}rd`;
    default:
      return `${n}th`;
  }
}

/** Symbol shown in scoreboard / commentary chips for one delivery. */
export function symbolForBall(ball) {
  if (!ball) return '';
  if (ball.is_wicket) return 'W';
  if (ball.extra_type === 'wide') return ball.runs > 1 ? `${ball.runs}wd` : 'wd';
  if (ball.extra_type === 'noball') {
    return ball.batter_runs ? `nb+${ball.batter_runs}` : 'nb';
  }
  return String(ball.runs ?? 0);
}

/** Visual tone for a delivery symbol chip. */
export function toneForSymbol(symbol) {
  const text = String(symbol);
  if (text === 'W') return 'wicket';
  if (text === '4' || text === '6' || text === 'nb+4' || text === 'nb+6') return 'boundary';
  if (text.includes('wd') || text.startsWith('nb')) return 'extra';
  if (text === '0') return 'dot';
  return 'normal';
}

export function toneForBall(ball) {
  return toneForSymbol(symbolForBall(ball));
}

/** Human over label, e.g. "1.4" (over.ball, 1-based over). The ball's `ball` field is the delivery number within the over. */
export function ballLabel(ball) {
  const over = ball?.over ?? 1;
  const within = ball?.ball ?? 1;
  return `${over}.${within}`;
}

export function bucketLabel(bucket) {
  return bucket === '11+' ? '11+ runs' : `${bucket} runs`;
}

export function chunk(list, size) {
  const out = [];
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size));
  return out;
}
