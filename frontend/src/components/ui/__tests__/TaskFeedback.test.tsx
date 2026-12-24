import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import TaskStatusBadge from '@/components/ui/TaskStatusBadge';
import TaskFeedback from '@/components/ui/TaskFeedback';

describe('unified task feedback components', () => {
  it('renders consistent status label across task families', () => {
    const { rerender } = render(<TaskStatusBadge family="analysis" status="RUNNING" />);
    expect(screen.getByText('进行中')).toBeInTheDocument();

    rerender(<TaskStatusBadge family="reindex" status="done" />);
    expect(screen.getByText('已完成')).toBeInTheDocument();

    rerender(<TaskStatusBadge family="outbox" status="dead_letter" />);
    expect(screen.getByText('失败')).toBeInTheDocument();
  });

  it('renders task feedback with title, status and result message', () => {
    render(
      <TaskFeedback
        family="index"
        status="ready"
        title="代码索引"
        message="索引完成"
        startedAt="12:00:00"
        finishedAt="12:00:05"
      />,
    );
    expect(screen.getByText('代码索引')).toBeInTheDocument();
    expect(screen.getByText('已完成')).toBeInTheDocument();
    expect(screen.getByText('索引完成')).toBeInTheDocument();
    expect(screen.getByText(/开始 12:00:00/)).toBeInTheDocument();
  });
});
