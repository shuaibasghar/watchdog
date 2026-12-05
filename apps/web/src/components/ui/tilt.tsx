"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";

/**
 * A surface that tilts towards the pointer in 3D and catches a light where the pointer is. It goes flat again when the
 * pointer leaves, and stays flat for touch screens and for people who ask for less motion (globals.css).
 */
export function Tilt({ className = "", max = 7, children, as: Tag = "div" }: { className?: string; max?: number; children: ReactNode; as?: "div" | "section" | "li" }) {
  const ref = useRef<HTMLElement | null>(null);

  function move(event: React.PointerEvent<HTMLElement>) {
    if (event.pointerType !== "mouse" || !ref.current) return;
    const box = ref.current.getBoundingClientRect();
    const x = (event.clientX - box.left) / box.width;
    const y = (event.clientY - box.top) / box.height;
    const style = ref.current.style;
    style.setProperty("--ry", `${(x - 0.5) * max * 2}deg`);
    style.setProperty("--rx", `${(0.5 - y) * max * 2}deg`);
    style.setProperty("--mx", `${x * 100}%`);
    style.setProperty("--my", `${y * 100}%`);
    style.setProperty("--shine", "1");
  }

  function leave() {
    const style = ref.current?.style;
    if (!style) return;
    style.setProperty("--rx", "0deg");
    style.setProperty("--ry", "0deg");
    style.setProperty("--shine", "0");
  }

  return (
    <Tag ref={ref as never} onPointerMove={move} onPointerLeave={leave} className={`tilt ${className}`}>
      {children}
    </Tag>
  );
}

/** A number that counts up to its new value when it changes, and flashes softly so the change is noticed. */
export function CountUp({ value, duration = 700 }: { value: number; duration?: number }) {
  const [shown, setShown] = useState(value);
  const [flash, setFlash] = useState(0);
  const from = useRef(value);

  useEffect(() => {
    const start = from.current;
    if (start === value) return;
    const began = performance.now();
    let frame = 0;
    const step = (now: number) => {
      const t = Math.min(1, (now - began) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(Math.round(start + (value - start) * eased));
      if (t < 1) frame = requestAnimationFrame(step);
      else {
        from.current = value;
        setFlash((n) => n + 1);
      }
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [value, duration]);

  return (
    <span key={flash} className={flash ? "flash px-0.5" : undefined}>
      {shown}
    </span>
  );
}
