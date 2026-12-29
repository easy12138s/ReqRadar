import type { ReactNode } from 'react';

export interface DefinitionItem {
  label: string;
  value: ReactNode;
}

export default function DefinitionList({ items }: { items: DefinitionItem[] }) {
  return (
    <dl className="rr-definition">
      {items.map((item, idx) => (
        <div key={`${item.label}-${idx}`} style={{ display: 'contents' }}>
          <dt>{item.label}</dt>
          <dd>{item.value ?? '—'}</dd>
        </div>
      ))}
    </dl>
  );
}
