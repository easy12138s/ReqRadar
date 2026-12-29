import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import EvidenceList, { evidenceStatusMeta, evidenceTypeLabel } from './EvidenceList';
import type { EvidenceItem } from '@/api/evidence';

const item: EvidenceItem = {
  evidence_id: 'ev-1',
  id: 'e1',
  evidence_type: 'inference',
  content: '唯一内容片段，用于验证展开后不重复渲染。',
  source_uri: 'step:15',
  confidence: 'low',
  dimension_refs: ['impact', 'risk'],
  status: 'discovered',
  observed_at: '2026-12-24T00:00:00Z',
};

describe('EvidenceList', () => {
  it('keeps one anchor id per evidence, avoids fake source links and does not duplicate expanded content', async () => {
    const user = userEvent.setup();
    const { container } = render(<EvidenceList items={[item]} sessionStatus="COMPLETED" />);

    expect(container.querySelectorAll('#evidence-S1')).toHaveLength(1);
    const firstArticle = screen.getAllByRole('button', { name: /S1/ })[0];
    expect(within(firstArticle).getAllByText(/唯一内容片段/)).toHaveLength(1);

    await user.click(firstArticle);

    expect(container.querySelectorAll('#evidence-S1')).toHaveLength(1);
    expect(within(firstArticle).getAllByText(/唯一内容片段/)).toHaveLength(1);
    expect(within(firstArticle).queryByRole('link', { name: /查看来源/ })).toBeNull();
    expect(within(firstArticle).getAllByText('step:15').length).toBeGreaterThan(0);
  });

  it('maps canonical backend EvidenceType and EvidenceStatus values with unknown fallback', () => {
    const canonicalTypes: Record<string, string> = {
      code_evidence: '代码证据',
      requirement_ref: '需求引用',
      architecture_doc: '架构文档',
      git_history: 'Git 历史',
      memory_ref: '记忆引用',
      tool_output: '工具输出',
      inference: '推理推断',
      constraint: '约束',
      risk_indicator: '风险指标',
      verification_result: '验证结果',
    };
    for (const [value, label] of Object.entries(canonicalTypes)) {
      expect(evidenceTypeLabel(value)).toBe(label);
    }
    expect(evidenceTypeLabel('legacy_tool')).toBe('legacy_tool');
    expect(evidenceTypeLabel('')).toBe('证据');

    expect(evidenceStatusMeta('discovered')?.label).toBe('已发现');
    expect(evidenceStatusMeta('verified')?.label).toBe('已验证');
    expect(evidenceStatusMeta('challenged')?.label).toBe('已质疑');
    expect(evidenceStatusMeta('superseded')?.label).toBe('已替代');
    expect(evidenceStatusMeta('deprecated')?.label).toBe('已废弃');
    expect(evidenceStatusMeta('unknown_status')).toEqual({ label: 'unknown_status', tone: 'neutral' });
    expect(evidenceStatusMeta(null)).toBeUndefined();
  });

  it('renders canonical evidence type and status labels', () => {
    render(<EvidenceList items={[{ ...item, evidence_type: 'code_evidence', status: 'challenged', dimension_refs: ['impact'] }]} sessionStatus="COMPLETED" />);
    expect(screen.getByText('代码证据')).toBeInTheDocument();
    expect(screen.getByText('已质疑')).toBeInTheDocument();
  });
});
