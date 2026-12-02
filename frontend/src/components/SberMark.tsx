import { useId } from "react";

/** Знак в стиле белорусского Сбера: зелёный градиент и белая галочка. */
export function SberMark({ className }: { className?: string }) {
  const gradientId = `sber-${useId().replace(/:/g, "")}`;
  return (
    <svg className={className} viewBox="0 0 40 40" role="img" aria-label="Сбер">
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#41d15f" />
          <stop offset="1" stopColor="#0a8f2f" />
        </linearGradient>
      </defs>
      <circle cx="20" cy="20" r="20" fill={`url(#${gradientId})`} />
      <path
        d="M11 21.4l5.5 5.5L29 13.6"
        fill="none"
        stroke="#fff"
        strokeWidth="4"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}
