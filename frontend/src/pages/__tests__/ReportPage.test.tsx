import { describe, expect, it, vi } from 'vitest';
import { localizeReportMarkdown } from '@/pages/ReportPage';

vi.mock('@/api/reports', () => ({
  generateReport: vi.fn(),
  getReportContent: vi.fn(),
  getReportStatus: vi.fn(),
}));

describe('localizeReportMarkdown', () => {
  it('localizes display text while preserving fenced code blocks and download source', () => {
    const raw = '时间 2026-12-28T10:00:00Z 可信度: high\n\n```json\n2026-12-28T10:00:00Z high\n```';
    const localized = localizeReportMarkdown(raw);
    expect(localized).toContain('可信度: 高');
    expect(localized).not.toContain('可信度: high');
    expect(localized).not.toContain('2026-12-28T10:00:00Z 可信度');
    expect(localized).toContain('```json\n2026-12-28T10:00:00Z high\n```');
  });
});
