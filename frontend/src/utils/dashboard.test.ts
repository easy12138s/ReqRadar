import { describe, expect, it } from 'vitest';
import type { SessionResponse } from '@/types';
import {
  countCompletedInLastDays,
  getSessionDurationSeconds,
  getSessionProgressLabel,
  getSessionTimestamp,
  getSessionTitle,
  matchesSessionFilter,
} from './dashboard';

function makeSession(overrides: Partial<SessionResponse> = {}): SessionResponse {
  return {
    session_id: 's1',
    project_id: 'p1',
    user_id: 'u1',
    requirement_text: '为认证模块实现邮箱登录功能',
    status: 'READY',
    config: {},
    created_at: '2026-12-20T10:00:00Z',
    started_at: null,
    finished_at: null,
    error_message: null,
    total_reasoning_steps: 0,
    last_checkpoint_version: 0,
    ...overrides,
  };
}

describe('dashboard session helpers', () => {
  it('uses report title when available and falls back to requirement text', () => {
    expect(getSessionTitle(makeSession())).toBe('为认证模块实现邮箱登录功能');
    expect(
      getSessionTitle(
        makeSession({
          report_data: { requirement_title: '标准需求标题' },
          requirement_text: '原始需求很长的描述',
        }),
      ),
    ).toBe('标准需求标题');
    expect(getSessionTitle(makeSession({ requirement_text: '  ' }))).toBe('未命名分析任务');
  });

  it('uses the latest available session timestamp', () => {
    const session = makeSession({
      created_at: '2026-12-20T10:00:00Z',
      started_at: '2026-12-20T10:05:00Z',
      finished_at: '2026-12-20T10:15:00Z',
    });
    expect(getSessionTimestamp(session).iso).toBe('2026-12-20T10:15:00Z');
    expect(getSessionDurationSeconds(session)).toBe(600);
  });

  it('describes real progress without fabricating percentages', () => {
    expect(
      getSessionProgressLabel(
        makeSession({ status: 'RUNNING', total_reasoning_steps: 4, total_tool_calls: 12 }),
      ),
    ).toBe('推理 4 步 · 工具 12 次');
    expect(getSessionProgressLabel(makeSession({ status: 'READY' }))).toBe('尚未开始');
    expect(
      getSessionProgressLabel(
        makeSession({
          status: 'COMPLETED',
          started_at: '2026-12-20T10:00:00Z',
          finished_at: '2026-12-20T10:02:30Z',
        }),
      ),
    ).toBe('耗时 2 分 30 秒');
    expect(
      getSessionProgressLabel(makeSession({ status: 'FAILED', error_message: 'LLM timeout' })),
    ).toBe('LLM timeout');
  });

  it('classifies filters and counts recent completed sessions from real timestamps', () => {
    const now = new Date().toISOString();
    const old = new Date(Date.now() - 10 * 24 * 3600 * 1000).toISOString();
    expect(matchesSessionFilter(makeSession({ status: 'RUNNING' }), 'active')).toBe(true);
    expect(matchesSessionFilter(makeSession({ status: 'READY' }), 'pending')).toBe(true);
    expect(matchesSessionFilter(makeSession({ status: 'FAILED' }), 'error')).toBe(true);
    const completed = [
      makeSession({ status: 'COMPLETED', finished_at: now }),
      makeSession({ status: 'COMPLETED', finished_at: old }),
      makeSession({ status: 'COMPLETED', started_at: null, finished_at: null, created_at: now }),
    ];
    expect(countCompletedInLastDays(completed, 7)).toBe(2);
  });
});
