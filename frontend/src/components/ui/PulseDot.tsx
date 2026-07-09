interface PulseDotProps {
  color?: string;
  size?: number;
}

export default function PulseDot({ color = 'var(--rr-accent)', size = 8 }: PulseDotProps) {
  return (
    <span
      style={{
        display: 'inline-block',
        width: `${size}px`,
        height: `${size}px`,
        borderRadius: '50%',
        backgroundColor: color,
        animation: 'pulse-dot 2s ease-in-out infinite',
      }}
    />
  );
}
