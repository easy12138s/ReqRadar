import { NavLink, useLocation } from 'react-router-dom';
import { useAnalysisScope } from '@/context/AnalysisContext';
import { analysisPaths } from '@/utils/analysisContext';

type SessionView = 'report' | 'process' | 'events' | 'checkpoints';

const TABS: Array<{ key: SessionView; label: string }> = [
  { key: 'report', label: '报告' },
  { key: 'process', label: '过程' },
  { key: 'events', label: '事件流' },
  { key: 'checkpoints', label: '检查点' },
];

/** 分析详情内部视图导航：报告为默认核心视图，过程/事件流/检查点为高级视图。 */
export default function SessionViewTabs({ sessionId, active }: { sessionId: string; active: SessionView }) {
  const scope = useAnalysisScope();
  const paths = analysisPaths(scope);
  const location = useLocation();
  const onReportDetail = location.pathname === paths.detail(sessionId);

  const toOf = (key: SessionView) => {
    if (key === 'report') return onReportDetail ? paths.detail(sessionId) : paths.report(sessionId);
    if (key === 'process') return paths.process(sessionId);
    if (key === 'events') return paths.events(sessionId);
    return paths.checkpoints(sessionId);
  };

  return (
    <nav className="rr-tabs session-view-tabs" aria-label="分析详情视图" role="tablist">
      {TABS.map((tab) => {
        const isActive = tab.key === active;
        return (
          <NavLink
            key={tab.key}
            to={toOf(tab.key)}
            role="tab"
            aria-selected={isActive}
            className={() => `rr-tab${isActive ? ' active' : ''}`}
          >
            {tab.label}
          </NavLink>
        );
      })}
    </nav>
  );
}
