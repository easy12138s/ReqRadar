import type { ReactNode } from 'react';

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  icon?: ReactNode;
  count?: number;
}

interface SegmentedProps<T extends string> {
  value: T;
  options: SegmentedOption<T>[];
  onChange: (value: T) => void;
  ariaLabel?: string;
}

export default function Segmented<T extends string>({ value, options, onChange, ariaLabel }: SegmentedProps<T>) {
  return (
    <div className="rr-segmented" role="tablist" aria-label={ariaLabel}>
      {options.map((opt) => {
        const active = opt.value === value;
        return (
          <button
            key={opt.value}
            type="button"
            role="tab"
            aria-selected={active}
            className={active ? 'active' : ''}
            onClick={() => onChange(opt.value)}
            onKeyDown={(e) => {
              if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
              e.preventDefault();
              const idx = options.findIndex((o) => o.value === value);
              const next = options[(idx + (e.key === 'ArrowRight' ? 1 : -1) + options.length) % options.length];
              if (next) onChange(next.value);
            }}
          >
            {opt.icon}
            {opt.label}
            {opt.count != null && <span className="rr-muted">{opt.count}</span>}
          </button>
        );
      })}
    </div>
  );
}
