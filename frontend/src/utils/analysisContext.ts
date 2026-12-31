export interface AnalysisPaths {
  list: string;
  new: string;
  detail: (sessionId: string) => string;
  process: (sessionId: string) => string;
  report: (sessionId: string) => string;
  events: (sessionId: string) => string;
  checkpoints: (sessionId: string) => string;
}

/** 分析中心全局路径：/analysis 与 /sessions/:sessionId*。 */
export const analysisPaths: AnalysisPaths = {
  list: '/analysis',
  new: '/analysis/new',
  detail: (sessionId) => `/sessions/${sessionId}`,
  process: (sessionId) => `/sessions/${sessionId}/process`,
  report: (sessionId) => `/sessions/${sessionId}/report`,
  events: (sessionId) => `/sessions/${sessionId}/events`,
  checkpoints: (sessionId) => `/sessions/${sessionId}/checkpoints`,
};
