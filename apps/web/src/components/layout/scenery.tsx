/**
 * The background: soft colour blobs that slowly change shape, and two shaded 3D shapes (a sphere and a ring) that float at the
 * very edges of the screen, half out of view, so they add depth without sitting next to the content (HCI: decoration must not
 * compete with information). Hidden from screen readers, behind everything, only on large screens, and still for people who ask
 * for less motion.
 */
export function Scenery() {
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-0 overflow-hidden">
      <div className="blob absolute -top-40 -left-32 size-[460px] bg-indigo-300/30" />
      <div className="blob absolute top-1/3 -right-40 size-[420px] bg-teal-200/35 [animation-delay:-7s]" />
      <div className="blob absolute -bottom-48 left-1/3 size-[480px] bg-pink-200/25 [animation-delay:-13s]" />

      <svg className="float-a absolute -top-10 -right-10 hidden size-40 opacity-45 xl:block" viewBox="0 0 100 100">
        <defs>
          <radialGradient id="sc-sphere" cx="0.35" cy="0.3" r="0.75">
            <stop offset="0" stopColor="#ffffff" />
            <stop offset="0.35" stopColor="#a5b4fc" />
            <stop offset="1" stopColor="#4f46e5" />
          </radialGradient>
        </defs>
        <circle cx="50" cy="50" r="40" fill="url(#sc-sphere)" />
      </svg>

      <svg className="float-b absolute -bottom-12 -left-12 hidden size-48 opacity-40 xl:block" viewBox="0 0 120 120">
        <defs>
          <linearGradient id="sc-ring" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#5eead4" />
            <stop offset="1" stopColor="#0d9488" />
          </linearGradient>
        </defs>
        <g className="spin-slow" style={{ transformOrigin: "60px 60px" }}>
          <ellipse cx="60" cy="60" rx="44" ry="18" fill="none" stroke="url(#sc-ring)" strokeWidth="12" />
        </g>
      </svg>
    </div>
  );
}
