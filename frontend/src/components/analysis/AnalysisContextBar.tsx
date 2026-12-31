import { Link } from 'react-router-dom';

/** 分析详情显式上下文条：统一回到分析中心。 */
export default function AnalysisContextBar() {
  return (
    <div className="analysis-context-bar" data-testid="analysis-context-bar" style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', marginBottom: 8 }}>
      <Link to="/analysis">返回分析中心</Link>
    </div>
  );
}
