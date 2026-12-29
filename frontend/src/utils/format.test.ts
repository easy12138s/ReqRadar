import { describe, expect, it } from 'vitest';
import { formatFractionPercent, formatPercent, formatScorePercent, humanizeFailureMessage, maskTechnicalIds, stripMarkdown } from './format';

describe('format helpers', () => {
  it('strips common markdown markers for card and row summaries', () => {
    expect(stripMarkdown('**存在但无效**，详见 `Rule` 与 [文档](https://example.com)')).toBe('存在但无效，详见 Rule 与 文档');
    expect(stripMarkdown('## 标题\n> 引用 **重点**')).toBe('标题 引用 重点');
    expect(stripMarkdown('截断的 `未闭合 与 **未闭合')).toBe('截断的 未闭合 与 未闭合');
  });

  it('masks raw UUID and localizes ISO timestamps in previews', () => {
    const text = maskTechnicalIds('project_id: 54697a62-3807-4dea-abee-c236953ae43d at 2026-12-28T10:00:00Z');
    expect(text).not.toContain('54697a62-3807-4dea-abee-c236953ae43d');
    expect(text).not.toMatch(/\d{4}-\d{2}-\d{2}T/);
    expect(text).toContain('[标识]');
  });

  it('humanizes raw SQL failures while keeping short plain errors', () => {
    expect(humanizeFailureMessage('LLM timeout')).toBe('LLM timeout');
    expect(humanizeFailureMessage('duplicate key value violates unique constraint "uq_events_session_sequence"')).toContain('重复记录');
    expect(humanizeFailureMessage('(sqlalchemy.exc.IntegrityError) INSERT INTO events VALUES (...)')).toContain('分析执行异常');
  });

  it('formats 0-100 percent fields without re-scaling low values', () => {
    expect(formatPercent(0)).toBe('0%');
    expect(formatPercent(0.5)).toBe('0.5%');
    expect(formatPercent(1)).toBe('1%');
    expect(formatPercent(1.5)).toBe('1.5%');
    expect(formatPercent(99.99)).toBe('99.99%');
    expect(formatPercent(null)).toBe('—');
    expect(formatFractionPercent(0.5)).toBe('50%');
    expect(formatScorePercent(0.5)).toBe('50%');
    expect(formatScorePercent(0.5)).not.toBe('0.5%');
  });
});
