export function BrandMark({ size = 36 }: { size?: number }) {
  return (
    <span
      className="relative inline-flex items-center justify-center rounded-[12px] bg-[linear-gradient(145deg,#ffb020,#ff6a00)] shadow-[0_10px_30px_-12px_rgba(255,122,26,0.9)]"
      style={{ width: size, height: size }}
      aria-hidden
    >
      <svg width={size * 0.58} height={size * 0.58} viewBox="0 0 24 24" fill="none">
        <path
          d="M3 17.5 8.2 9l4.1 5.1L15.4 10 21 19"
          stroke="#160a02"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="18.4" cy="6.2" r="2.4" fill="#160a02" />
      </svg>
    </span>
  );
}
