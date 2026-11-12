import { useEffect, useRef, useState } from 'react';

import { useFormat } from '@/i18n/format';

const DURATION_MS = 900;

const easeOutCubic = (progress: number) => 1 - (1 - progress) ** 3;

function prefersReducedMotion(): boolean {
  return window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ?? false;
}

/** Counts from the previous value to `value`; with reduced motion it jumps straight there. */
function useCountUp(value: number, duration = DURATION_MS): number {
  const reduced = prefersReducedMotion();
  const [shown, setShown] = useState(0);
  const current = useRef(0);

  useEffect(() => {
    if (reduced) return;
    const from = current.current;
    if (from === value) return;
    const start = performance.now();
    let frame = requestAnimationFrame(function step(now) {
      const progress = Math.min(1, (now - start) / duration);
      current.current = from + (value - from) * easeOutCubic(progress);
      setShown(current.current);
      if (progress < 1) frame = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(frame);
  }, [value, duration, reduced]);

  return reduced ? value : Math.round(shown);
}

export function AnimatedNumber({ value, className }: { value: number; className?: string }) {
  const format = useFormat();
  const shown = useCountUp(value);
  return (
    <span className={className ? `tabular ${className}` : 'tabular'}>{format.number(shown)}</span>
  );
}
