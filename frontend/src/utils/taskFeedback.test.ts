import { describe, expect, it } from 'vitest';
import { getTaskFamilyLabel, getTaskStatusPresentation, normalizeTaskStatus } from '@/utils/taskFeedback';

describe('taskFeedback normalization', () => {
  it('maps analysis states', () => {
    expect(normalizeTaskStatus('analysis', 'READY')).toBe('pending');
    expect(normalizeTaskStatus('analysis', 'RUNNING')).toBe('running');
    expect(normalizeTaskStatus('analysis', 'COMPLETED')).toBe('success');
    expect(normalizeTaskStatus('analysis', 'WAITING_INPUT')).toBe('warning');
    expect(normalizeTaskStatus('analysis', 'FAILED')).toBe('error');
    expect(normalizeTaskStatus('analysis', 'CANCELLED')).toBe('cancelled');
  });

  it('maps index, reindex and outbox states into same vocabulary', () => {
    expect(normalizeTaskStatus('index', 'ready')).toBe('success');
    expect(normalizeTaskStatus('profile_scan', 'failed')).toBe('error');
    expect(normalizeTaskStatus('reindex', 'running')).toBe('running');
    expect(normalizeTaskStatus('reindex', 'done')).toBe('success');
    expect(normalizeTaskStatus('outbox', 'processing')).toBe('running');
    expect(normalizeTaskStatus('outbox', 'delivered')).toBe('success');
    expect(normalizeTaskStatus('outbox', 'dead_letter')).toBe('error');
    expect(getTaskStatusPresentation('outbox', 'dead_letter').label).toBe('失败');
  });

  it('maps report and unknown states with stable labels', () => {
    expect(normalizeTaskStatus('report', 'completed')).toBe('success');
    expect(normalizeTaskStatus('report', 'failed')).toBe('error');
    expect(normalizeTaskStatus('operation', null)).toBe('idle');
    expect(normalizeTaskStatus('analysis', 'SOMETHING_NEW')).toBe('unknown');
    expect(getTaskFamilyLabel('analysis')).toBe('分析任务');
    expect(getTaskFamilyLabel('index')).toBe('代码索引');
  });
});
