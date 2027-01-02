import { useMemo, useState } from 'react';

export interface DiffLine {
  type: 'same' | 'added' | 'removed';
  text: string;
}

/** 基于公共前后缀裁剪 + LCS 的真实行级差异（插入一行不会把后续全文误报为增删）。 */
export function diffLines(prev: string, next: string): DiffLine[] {
  const a = String(prev ?? '').replace(/\r\n/g, '\n').split('\n');
  const b = String(next ?? '').replace(/\r\n/g, '\n').split('\n');
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1;
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA -= 1;
    endB -= 1;
  }
  const out: DiffLine[] = a.slice(0, start).map((text) => ({ type: 'same', text }));
  const midA = a.slice(start, endA);
  const midB = b.slice(start, endB);
  const n = midA.length;
  const m = midB.length;
  if (n === 0 && m === 0) {
    // no-op
  } else if (n * m > 1_000_000) {
    for (const text of midA) out.push({ type: 'removed', text });
    for (const text of midB) out.push({ type: 'added', text });
  } else {
    const width = m + 1;
    const dp = new Uint32Array((n + 1) * width);
    for (let i = n - 1; i >= 0; i -= 1) {
      for (let j = m - 1; j >= 0; j -= 1) {
        const idx = i * width + j;
        if (midA[i] === midB[j]) dp[idx] = dp[(i + 1) * width + (j + 1)] + 1;
        else dp[idx] = Math.max(dp[(i + 1) * width + j], dp[i * width + (j + 1)]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (midA[i] === midB[j]) {
        out.push({ type: 'same', text: midA[i] });
        i += 1;
        j += 1;
      } else if (dp[(i + 1) * width + j] >= dp[i * width + (j + 1)]) {
        out.push({ type: 'removed', text: midA[i] });
        i += 1;
      } else {
        out.push({ type: 'added', text: midB[j] });
        j += 1;
      }
    }
    for (; i < n; i += 1) out.push({ type: 'removed', text: midA[i] });
    for (; j < m; j += 1) out.push({ type: 'added', text: midB[j] });
  }
  for (const text of a.slice(endA)) out.push({ type: 'same', text });
  return out;
}

interface FoldRow {
  kind: 'line' | 'fold';
  line?: DiffLine;
  count?: number;
  foldKey?: string;
}

export default function DiffView({ prev, next }: { prev: string; next: string }) {
  const lines = useMemo(() => diffLines(prev, next), [prev, next]);
  const [expandedFolds, setExpandedFolds] = useState<Record<string, boolean>>({});
  const [showAll, setShowAll] = useState(false);

  const rows = useMemo(() => {
    if (showAll) return lines.map((line) => ({ kind: 'line', line }) as FoldRow);
    const result: FoldRow[] = [];
    let i = 0;
    while (i < lines.length) {
      if (lines[i].type !== 'same') {
        result.push({ kind: 'line', line: lines[i] });
        i += 1;
        continue;
      }
      let j = i;
      while (j < lines.length && lines[j].type === 'same') j += 1;
      const run = lines.slice(i, j);
      if (run.length <= 7) {
        for (const line of run) result.push({ kind: 'line', line });
      } else {
        const head = i === 0 ? 0 : 3;
        const tail = j === lines.length ? 0 : 3;
        for (const line of run.slice(0, head)) result.push({ kind: 'line', line });
        const foldKey = `fold-${i}-${j}`;
        if (expandedFolds[foldKey]) {
          for (const line of run.slice(head, run.length - tail)) result.push({ kind: 'line', line });
          result.push({ kind: 'fold', count: 0, foldKey });
        } else {
          result.push({ kind: 'fold', count: run.length - head - tail, foldKey });
        }
        for (const line of run.slice(run.length - tail)) result.push({ kind: 'line', line });
      }
      i = j;
    }
    return result;
  }, [lines, showAll, expandedFolds]);

  const changedCount = lines.filter((l) => l.type !== 'same').length;

  return (
    <div data-testid="lcs-diff-view">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, fontSize: 12, color: 'var(--color-text-secondary)' }}>
        <span>差异对比（基于 LCS 行级算法，共 {changedCount} 处变动行）</span>
        <button type="button" className="ws-pill-btn" onClick={() => setShowAll((v) => !v)}>{showAll ? '折叠未改动部分' : '显示全部行'}</button>
      </div>
      <div style={{ background: '#FCFCFD', border: '1px solid var(--color-divider)', borderRadius: 8, padding: 6, overflowX: 'auto' }}>
        {rows.map((row, idx) => {
          if (row.kind === 'fold') {
            if (!row.count) return null;
            return (
              <button
                key={`${row.foldKey}-${idx}`}
                type="button"
                className="ws-diff-fold"
                style={{ display: 'block', width: '100%', border: 'none' }}
                onClick={() => setExpandedFolds((s) => ({ ...s, [row.foldKey!]: true }))}
              >
                展开 {row.count} 行未改动内容
              </button>
            );
          }
          const line = row.line!;
          return (
            <div key={idx} className={`ws-diff-line ${line.type === 'added' ? 'ws-diff-added' : line.type === 'removed' ? 'ws-diff-removed' : ''}`}>
              {line.type === 'added' ? '+ ' : line.type === 'removed' ? '- ' : '  '}{line.text || ' '}
            </div>
          );
        })}
      </div>
    </div>
  );
}
