import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import AnalysisContextBar from '@/components/analysis/AnalysisContextBar';

function wrap(node: React.ReactNode) {
  return render(<MemoryRouter>{node}</MemoryRouter>);
}

describe('AnalysisContextBar', () => {
  it('shows back to analysis center without project context', () => {
    wrap(<AnalysisContextBar />);
    expect(screen.getByRole('link', { name: '返回分析中心' })).toHaveAttribute('href', '/analysis');
    expect(screen.queryByText(/当前项目/)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: '返回项目' })).not.toBeInTheDocument();
  });
});
