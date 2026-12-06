/**
 * The WhatsApp mark, drawn here (a round speech bubble with a tail and a phone handset), so the WhatsApp page and menu item are
 * recognised at a glance. `currentColor`, so it takes the colour of the text around it; `filled` gives the green badge version.
 */
export function WhatsAppIcon({ className = "size-[18px]", filled = false }: { className?: string; filled?: boolean }) {
  return (
    <svg aria-hidden viewBox="0 0 32 32" className={`shrink-0 ${className}`}>
      {filled && <circle cx="16" cy="16" r="16" fill="#25D366" />}
      <path
        d="M16 5.2c-5.96 0-10.8 4.7-10.8 10.5 0 2 .58 3.88 1.6 5.48L5.3 26.5l5.5-1.43a11 11 0 0 0 5.2 1.3c5.96 0 10.8-4.7 10.8-10.5S21.96 5.2 16 5.2Z"
        fill="none"
        stroke={filled ? "#fff" : "currentColor"}
        strokeWidth="2.2"
        strokeLinejoin="round"
      />
      <path
        d="M12.3 10.4c.3 0 .6 0 .8.5l1.1 2.6c.1.3 0 .6-.2.8l-.8.9c-.2.2-.2.5 0 .8.5.9 1.2 1.7 2 2.4.8.7 1.6 1.2 2.6 1.6.3.1.6 0 .8-.2l.9-1.1c.2-.3.5-.3.8-.2l2.5 1.2c.3.2.5.4.4.8-.2 1.2-1.4 2.2-2.6 2.2-1.3 0-3.6-.7-5.8-2.7-2.3-2.1-3.3-4.4-3.4-5.8-.1-1.4.9-2.6 1.9-2.8h.9Z"
        fill={filled ? "#fff" : "currentColor"}
      />
    </svg>
  );
}
