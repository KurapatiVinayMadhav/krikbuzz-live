import { Link } from 'react-router-dom';

export function BrandMark({ size = 34 }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      role="img"
      aria-label="Krikbuzz Live logo"
      className="brand-mark"
    >
      <defs>
        <linearGradient id="kb-brand-bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#16264a" />
          <stop offset="100%" stopColor="#070d1c" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="17" fill="url(#kb-brand-bg)" />
      <rect x="1" y="1" width="62" height="62" rx="16" fill="none" stroke="rgba(184,255,61,0.45)" strokeWidth="1.5" />
      <circle cx="33" cy="33" r="19" fill="none" stroke="#b8ff3d" strokeWidth="2.6" />
      <path
        d="M24 22v22M24 33l11-11M24 33l11 11"
        fill="none"
        stroke="#f4f7ff"
        strokeWidth="4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="46" cy="21" r="4.2" fill="#ff5d73" />
    </svg>
  );
}

export default function Brand({ to = '/', compact = false }) {
  return (
    <Link to={to} className={`brand${compact ? ' brand--compact' : ''}`} aria-label="Krikbuzz Live home">
      <BrandMark />
      <span className="brand-word">
        KRIKBUZZ<span className="brand-live">LIVE</span>
      </span>
    </Link>
  );
}
