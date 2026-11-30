/**
 * The loader used everywhere in the dashboard: a small watchdog that wags its ears and blinks inside a glowing ring.
 * It is pure SVG and CSS (see globals.css), so it costs nothing to load, and it stands still for people who ask for less motion.
 */
export function WatchDogLoader({ size = 72 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 80 80" aria-hidden="true" className="drop-shadow-[0_0_10px_rgba(0,240,255,0.45)]">
      {/* The glowing ring that goes round */}
      <circle cx="40" cy="40" r="37" fill="none" stroke="rgba(0,240,255,0.15)" strokeWidth="2" />
      <g className="wd-ring">
        <circle cx="40" cy="40" r="37" fill="none" stroke="#00f0ff" strokeWidth="2.5" strokeLinecap="round" strokeDasharray="46 190" />
      </g>

      {/* Floppy ears */}
      <g className="wd-ear wd-ear-left">
        <path d="M22 26 C12 24 8 38 13 48 C18 52 24 46 25 38 Z" fill="#101a2b" stroke="#00f0ff" strokeWidth="1.6" strokeLinejoin="round" />
      </g>
      <g className="wd-ear wd-ear-right">
        <path d="M58 26 C68 24 72 38 67 48 C62 52 56 46 55 38 Z" fill="#101a2b" stroke="#00f0ff" strokeWidth="1.6" strokeLinejoin="round" />
      </g>

      {/* Face */}
      <ellipse cx="40" cy="41" rx="19" ry="18" fill="#0c1424" stroke="#00f0ff" strokeWidth="1.8" />
      <ellipse cx="40" cy="49" rx="9.5" ry="7.5" fill="#142038" />

      {/* Eyes */}
      <g className="wd-eyes">
        <ellipse cx="32.5" cy="37" rx="2.6" ry="3" fill="#e8f0ff" />
        <ellipse cx="47.5" cy="37" rx="2.6" ry="3" fill="#e8f0ff" />
        <circle cx="33.2" cy="36.2" r="0.9" fill="#05070b" />
        <circle cx="48.2" cy="36.2" r="0.9" fill="#05070b" />
      </g>

      {/* Nose, mouth and a little tongue */}
      <ellipse cx="40" cy="45.5" rx="3.2" ry="2.3" fill="#ff2d95" />
      <path d="M40 47.8 V50.5 M40 50.5 C37.5 53 34.5 52.2 34 50.2 M40 50.5 C42.5 53 45.5 52.2 46 50.2" fill="none" stroke="#8b9bb4" strokeWidth="1.3" strokeLinecap="round" />
      <path className="wd-tongue" d="M37.6 52.4 C37.6 57 42.4 57 42.4 52.4 Z" fill="#ff6fa8" />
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
