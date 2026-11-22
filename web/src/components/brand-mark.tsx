export function BrandMark({ size = 22 }: { size?: number }) {
  return (
    <span
      className="inline-flex items-center justify-center bg-signal"
      style={{ width: size, height: size, borderRadius: 2 }}
      aria-hidden
    >
      <svg width={size * 0.62} height={size * 0.62} viewBox="0 0 24 24" fill="none">
        <path
          d="M4 18 9 7l3.6 6.4L16 9l4 9"
          stroke="var(--color-on-signal)"
          strokeWidth="2.6"
          strokeLinecap="square"
          strokeLinejoin="miter"
        />
      </svg>
    </span>
  );
}
