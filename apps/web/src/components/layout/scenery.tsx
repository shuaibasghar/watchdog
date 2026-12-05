/**
 * The background: soft colour blobs that slowly change shape, and a few shaded 3D shapes (a sphere, a ring, a cube, a pill)
 * that float. Pure decoration: hidden from screen readers, behind everything, and still for people who ask for less motion.
 */
export function Scenery() {
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-0 overflow-hidden">
      <div className="blob absolute -top-32 -left-24 size-[420px] bg-indigo-300/35" />
      <div className="blob absolute top-1/3 -right-32 size-[380px] bg-teal-200/40 [animation-delay:-7s]" />
      <div className="blob absolute -bottom-40 left-1/3 size-[460px] bg-pink-200/30 [animation-delay:-13s]" />

      {/* A glossy sphere */}
      <svg className="float-a absolute top-[12%] right-[8%] size-28 opacity-80" viewBox="0 0 100 100">
        <defs>
          <radialGradient id="sc-sphere" cx="0.35" cy="0.3" r="0.75">
            <stop offset="0" stopColor="#ffffff" />
            <stop offset="0.35" stopColor="#a5b4fc" />
            <stop offset="1" stopColor="#4f46e5" />
          </radialGradient>
        </defs>
        <ellipse cx="50" cy="94" rx="26" ry="4" fill="rgba(15,23,42,0.08)" />
        <circle cx="50" cy="46" r="38" fill="url(#sc-sphere)" />
      </svg>

      {/* A ring (torus seen from the side) */}
      <svg className="float-b absolute bottom-[14%] left-[6%] size-36 opacity-70" viewBox="0 0 120 120">
        <defs>
          <linearGradient id="sc-ring" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#5eead4" />
            <stop offset="1" stopColor="#0d9488" />
          </linearGradient>
        </defs>
        <g className="spin-slow" style={{ transformOrigin: "60px 60px" }}>
          <ellipse cx="60" cy="60" rx="44" ry="18" fill="none" stroke="url(#sc-ring)" strokeWidth="12" />
          <ellipse cx="60" cy="56" rx="44" ry="18" fill="none" stroke="rgba(255,255,255,0.6)" strokeWidth="2" />
        </g>
      </svg>

      {/* An isometric cube */}
      <svg className="float-a absolute top-[55%] right-[22%] size-20 opacity-60 [animation-delay:-5s]" viewBox="0 0 100 100">
        <polygon points="50,8 90,30 50,52 10,30" fill="#c7d2fe" />
        <polygon points="10,30 50,52 50,94 10,72" fill="#818cf8" />
        <polygon points="90,30 50,52 50,94 90,72" fill="#6366f1" />
      </svg>

      {/* A pill */}
      <svg className="float-b absolute top-[22%] left-[38%] size-16 opacity-55 [animation-delay:-9s]" viewBox="0 0 100 100">
        <defs>
          <linearGradient id="sc-pill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stopColor="#fbcfe8" />
            <stop offset="1" stopColor="#db2777" />
          </linearGradient>
        </defs>
        <rect x="18" y="36" width="64" height="28" rx="14" fill="url(#sc-pill)" transform="rotate(-30 50 50)" />
      </svg>
    </div>
  );
}
