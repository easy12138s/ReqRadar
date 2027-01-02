import { Children, Fragment, isValidElement, cloneElement, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import ReactMarkdown from 'react-markdown';
import client from '@/api/client';

interface MarkdownContentProps {
  content: string;
  onCitationClick?: (code: string) => void;
  className?: string;
  projectId?: string;
  /** evidence_id -> 人类可读编号（如 S1），用于把 {{evidence:id}} 渲染成可点击证据胶囊 */
  evidenceLabels?: Record<string, string>;
  /** 标题层级偏移（如报告嵌入页面时传 1，使 Markdown # 渲染为 h2，保持页面唯一 h1） */
  headingOffset?: number;
}

function AssetImage({ src, alt, projectId }: { src?: string; alt?: string; projectId?: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const assetId = src?.startsWith('asset://') ? src.slice('asset://'.length) : '';
  useEffect(() => {
    if (!assetId || !projectId || assetId === 'unavailable') {
      setUrl(null);
      return undefined;
    }
    let revoked = false;
    let objectUrl: string | null = null;
    setFailed(false);
    client.get(`/projects/${projectId}/documents/assets/${assetId}`, { responseType: 'blob' })
      .then((res) => {
        if (revoked) return;
        objectUrl = URL.createObjectURL(res.data as Blob);
        setUrl(objectUrl);
      })
      .catch(() => { if (!revoked) setFailed(true); });
    return () => {
      revoked = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [assetId, projectId]);
  if (assetId && projectId && url) {
    return <img src={url} alt={alt || '需求文档图片'} style={{ maxWidth: '100%', borderRadius: 6, margin: '8px 0' }} />;
  }
  if (assetId) {
    return (
      <span className="rr-muted" style={{ display: 'inline-block', padding: '4px 8px', border: '1px dashed var(--color-border)', borderRadius: 4, fontSize: 'var(--text-xs)' }}>
        {failed || assetId === 'unavailable' ? '图片加载失败' : '图片'}：{alt || assetId}
      </span>
    );
  }
  return <img src={src} alt={alt || ''} style={{ maxWidth: '100%' }} />;
}

interface MarkdownTableBlock {
  header: string[];
  rows: string[][];
}

type MarkdownBlock = { type: 'markdown'; text: string } | ({ type: 'table' } & MarkdownTableBlock);

function splitTableRow(line: string): string[] {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
}
function isTableRow(line: string): boolean {
  const t = line.trim();
  return t.includes('|') && (t.startsWith('|') || t.endsWith('|'));
}
function isTableSeparator(line: string): boolean {
  const t = line.trim();
  if (!t.includes('-')) return false;
  const cells = splitTableRow(t);
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

/** 兼容 GFM 表格（包括表格行之间夹空行的报告输出）并拆分普通 Markdown。 */
export function splitMarkdownBlocks(markdown: string): MarkdownBlock[] {
  const lines = markdown.split('\n');
  const blocks: MarkdownBlock[] = [];
  let buffer: string[] = [];
  let inCodeFence = false;
  let i = 0;
  const flush = () => {
    if (buffer.length) {
      blocks.push({ type: 'markdown', text: buffer.join('\n') });
      buffer = [];
    }
  };
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim().startsWith('```')) {
      inCodeFence = !inCodeFence;
      buffer.push(line);
      i += 1;
      continue;
    }
    if (!inCodeFence && isTableRow(line) && i + 1 < lines.length && isTableSeparator(lines[i + 1])) {
      flush();
      const header = splitTableRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length) {
        if (isTableRow(lines[i])) {
          const cells = splitTableRow(lines[i]);
          while (cells.length < header.length) cells.push('');
          rows.push(cells.slice(0, header.length));
          i += 1;
          continue;
        }
        if (lines[i].trim() === '') {
          let j = i + 1;
          while (j < lines.length && lines[j].trim() === '') j += 1;
          if (j < lines.length && isTableRow(lines[j])) { i += 1; continue; }
        }
        break;
      }
      blocks.push({ type: 'table', header, rows });
      continue;
    }
    buffer.push(line);
    i += 1;
  }
  flush();
  return blocks;
}

export function extractMarkdownHeadings(content: string): { id: string; text: string; level: number }[] {
  const headings: { id: string; text: string; level: number }[] = [];
  let inFence = false;
  content.split('\n').forEach((line) => {
    if (line.trim().startsWith('```')) { inFence = !inFence; return; }
    if (inFence) return;
    const m = /^(#{1,4})\s+(.+?)\s*$/.exec(line);
    if (m) {
      const text = m[2].replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
      headings.push({ id: `section-${headings.length + 1}`, text, level: m[1].length });
    }
  });
  return headings;
}

function renderCitations(
  children: ReactNode,
  onCitationClick?: (code: string) => void,
  evidenceLabels?: Record<string, string>,
): ReactNode {
  return Children.map(children, (child) => {
    if (typeof child === 'string') {
      if (!onCitationClick || (!/\[S\d+\]/.test(child) && !child.includes('{{evidence:'))) return child;
      const parts = child.split(/(\[S\d+\]|\{\{evidence:[^}]+\}\})/g);
      return parts.map((part, idx) => {
        const m = /^\[(S\d+)\]$/.exec(part);
        if (m) {
          return (
            <button
              key={`${part}-${idx}`}
              type="button"
              className="rr-citation"
              onClick={() => onCitationClick(m[1])}
              aria-label={`定位证据 ${m[1]}`}
            >
              {part}
            </button>
          );
        }
        const ev = /^\{\{evidence:([^}]+)\}\}$/.exec(part);
        if (ev) {
          const eid = ev[1].trim();
          const label = evidenceLabels?.[eid] || `证据 ${eid.slice(-4)}`;
          return (
            <button
              key={`${part}-${idx}`}
              type="button"
              className="rr-citation"
              title={`证据引用：${eid}`}
              onClick={() => onCitationClick(label)}
              aria-label={`定位证据 ${label}`}
            >
              [{label}]
            </button>
          );
        }
        return part;
      });
    }
    if (isValidElement(child) && (child.props as { children?: ReactNode }).children) {
      const props = child.props as { children?: ReactNode };
      return cloneElement(child as React.ReactElement<{ children?: ReactNode }>, {
        children: renderCitations(props.children, onCitationClick, evidenceLabels),
      });
    }
    return child;
  });
}

/** 全站统一 Markdown 渲染器（报告/发布说明/知识正文）。 */
export default function MarkdownContent({ content, onCitationClick, className, projectId, evidenceLabels, headingOffset = 0 }: MarkdownContentProps) {
  const blocks = splitMarkdownBlocks(content);
  const headingMeta = extractMarkdownHeadings(content);
  // 标题 id 在父组件渲染阶段按文档顺序确定性分配，不在子组件渲染中累加，兼容 StrictMode。
  let headingCursor = 0;

  const renderMarkdownText = (text: string, blockIdx: number): ReactNode[] => {
    const lines = text.split('\n');
    const nodes: ReactNode[] = [];
    let buffer: string[] = [];
    let inFence = false;
    let segment = 0;
    const flush = () => {
      if (!buffer.length) return;
      const chunk = buffer.join('\n');
      buffer = [];
      if (!chunk.trim()) return;
      nodes.push(
        <ReactMarkdown
          key={`md-${blockIdx}-${segment++}`}
          components={{
            p: ({ children }) => <p>{renderCitations(children, onCitationClick, evidenceLabels)}</p>,
            li: ({ children }) => <li>{renderCitations(children, onCitationClick, evidenceLabels)}</li>,
            td: ({ children }) => <td>{renderCitations(children, onCitationClick, evidenceLabels)}</td>,
            th: ({ children }) => <th>{renderCitations(children, onCitationClick, evidenceLabels)}</th>,
            a: ({ href, children }) => (
              <a href={href} target={href?.startsWith('http') ? '_blank' : undefined} rel="noreferrer">
                {children}
              </a>
            ),
            img: ({ src, alt }) => <AssetImage src={src} alt={alt} projectId={projectId} />,
          }}
        >
          {chunk}
        </ReactMarkdown>,
      );
    };
    for (const line of lines) {
      if (line.trim().startsWith('```')) {
        inFence = !inFence;
        buffer.push(line);
        continue;
      }
      if (!inFence) {
        const m = /^(#{1,4})\s+(.+?)\s*$/.exec(line);
        if (m) {
          flush();
          const meta = headingMeta[headingCursor] ?? { id: `section-${headingCursor + 1}`, text: m[2], level: m[1].length };
          headingCursor += 1;
          const level = meta.level;
          const renderedLevel = Math.min(4, Math.max(1, level + headingOffset));
          const HeadingTag = `h${renderedLevel}` as 'h1' | 'h2' | 'h3' | 'h4';
          nodes.push(
            <HeadingTag key={`hd-${blockIdx}-${segment++}`} id={meta.id}>
              {renderCitations(meta.text, onCitationClick, evidenceLabels)}
            </HeadingTag>,
          );
          continue;
        }
      }
      buffer.push(line);
    }
    flush();
    return nodes;
  };

  return (
    <div className={`rr-markdown${headingOffset ? ' rr-markdown--offset' : ''}${className ? ` ${className}` : ''}`}>
      {blocks.map((block, idx) => {
        if (block.type === 'table') {
          return (
            <div key={idx} style={{ overflowX: 'auto', margin: '12px 0' }}>
              <table>
                <thead>
                  <tr>{block.header.map((cell, i) => <th key={i}>{renderCitations(cell || '\u00A0', onCitationClick, evidenceLabels)}</th>)}</tr>
                </thead>
                <tbody>
                  {block.rows.map((row, r) => (
                    <tr key={r}>{row.map((cell, c) => <td key={c}>{renderCitations(cell || '\u00A0', onCitationClick, evidenceLabels)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return <Fragment key={idx}>{renderMarkdownText(block.text, idx)}</Fragment>;
      })}
    </div>
  );
}
