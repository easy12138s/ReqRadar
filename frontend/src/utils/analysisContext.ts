export type AnalysisScope =
  | { kind: 'global' }
  | { kind: 'project'; projectId: string };

export function globalAnalysisScope(): AnalysisScope {
  return { kind: 'global' };
}

export function projectAnalysisScope(projectId: string): AnalysisScope {
  return { kind: 'project', projectId };
}

export interface AnalysisPaths {
  list: string;
  new: string;
  detail: (sessionId: string) => string;
  process: (sessionId: string) => string;
  report: (sessionId: string) => string;
  events: (sessionId: string) => string;
  checkpoints: (sessionId: string) => string;
}

/** 统一生成全局 / 项目内分析路径，避免页面硬编码 /sessions 或 /projects 路由。 */
export function analysisPaths(scope: AnalysisScope): AnalysisPaths {
  if (scope.kind === 'project') {
    const base = `/projects/${scope.projectId}/analysis`;
    return {
      list: base,
      new: `${base}/new`,
      detail: (sessionId) => `${base}/${sessionId}`,
      process: (sessionId) => `${base}/${sessionId}/process`,
      report: (sessionId) => `${base}/${sessionId}/report`,
      events: (sessionId) => `${base}/${sessionId}/events`,
      checkpoints: (sessionId) => `${base}/${sessionId}/checkpoints`,
    };
  }
  return {
    list: '/analysis',
    new: '/analysis/new',
    detail: (sessionId) => `/sessions/${sessionId}`,
    process: (sessionId) => `/sessions/${sessionId}/process`,
    report: (sessionId) => `/sessions/${sessionId}/report`,
    events: (sessionId) => `/sessions/${sessionId}/events`,
    checkpoints: (sessionId) => `/sessions/${sessionId}/checkpoints`,
  };
}
