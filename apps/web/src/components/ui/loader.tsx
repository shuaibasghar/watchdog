/**
 * The watchdog: a small dog that wags its ears, blinks and pants inside a turning ring. It is the loader everywhere in the
 * dashboard AND the logo (`calm`: the ring turns slowly). Pure SVG and CSS (see globals.css), so it costs nothing to load, and
 * it stands still for people who ask for less motion.
 */
export function WatchDogLoader({ size = 72, calm = false, className = "" }: { size?: number; calm?: boolean; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 80 80"
      aria-hidden="true"
      className={`${calm ? "wd-calm" : ""} drop-shadow-[0_6px_14px_rgba(79,70,229,0.28)] ${className}`}
    >
      <defs>
        <linearGradient id="wd-ring-grad" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#4f46e5" />
          <stop offset="1" stopColor="#0d9488" />
        </linearGradient>
        <radialGradient id="wd-face-grad" cx="0.38" cy="0.3" r="0.8">
          <stop offset="0" stopColor="#ffffff" />
          <stop offset="1" stopColor="#e0e7ff" />
        </radialGradient>
      </defs>

      {/* The ring that goes round */}
      <circle cx="40" cy="40" r="37" fill="#ffffff" stroke="rgba(79,70,229,0.14)" strokeWidth="2" />
      <g className="wd-ring">
        <circle cx="40" cy="40" r="37" fill="none" stroke="url(#wd-ring-grad)" strokeWidth="3" strokeLinecap="round" strokeDasharray="56 180" />
      </g>

      {/* Floppy ears */}
      <g className="wd-ear wd-ear-left">
        <path d="M22 26 C12 24 8 38 13 48 C18 52 24 46 25 38 Z" fill="#4f46e5" stroke="#3730a3" strokeWidth="1.4" strokeLinejoin="round" />
      </g>
      <g className="wd-ear wd-ear-right">
        <path d="M58 26 C68 24 72 38 67 48 C62 52 56 46 55 38 Z" fill="#4f46e5" stroke="#3730a3" strokeWidth="1.4" strokeLinejoin="round" />
      </g>

      {/* Face */}
      <ellipse cx="40" cy="41" rx="19" ry="18" fill="url(#wd-face-grad)" stroke="#4f46e5" strokeWidth="1.8" />
      <ellipse cx="40" cy="49" rx="9.5" ry="7.5" fill="#c7d2fe" />

      {/* Eyes */}
      <g className="wd-eyes">
        <ellipse cx="32.5" cy="37" rx="2.6" ry="3" fill="#1e1b4b" />
        <ellipse cx="47.5" cy="37" rx="2.6" ry="3" fill="#1e1b4b" />
        <circle cx="33.4" cy="36" r="0.9" fill="#ffffff" />
        <circle cx="48.4" cy="36" r="0.9" fill="#ffffff" />
      </g>

      {/* Nose, mouth and a little tongue */}
      <ellipse cx="40" cy="45.5" rx="3.2" ry="2.3" fill="#1e1b4b" />
      <path d="M40 47.8 V50.5 M40 50.5 C37.5 53 34.5 52.2 34 50.2 M40 50.5 C42.5 53 45.5 52.2 46 50.2" fill="none" stroke="#3730a3" strokeWidth="1.3" strokeLinecap="round" />
      <path className="wd-tongue" d="M37.6 52.4 C37.6 57 42.4 57 42.4 52.4 Z" fill="#db2777" />
    </svg>
  );
}

/** Three dots that bounce one after the other, to sit after the loading text. */
export function BouncingDots() {
  return (
    <span aria-hidden="true" className="ml-1 inline-flex gap-0.5 align-middle">
      <span className="wd-dot size-1 rounded-full bg-cyan" />
      <span className="wd-dot size-1 rounded-full bg-cyan [animation-delay:0.15s]" />
      <span className="wd-dot size-1 rounded-full bg-cyan [animation-delay:0.3s]" />
    </span>
  );
}
