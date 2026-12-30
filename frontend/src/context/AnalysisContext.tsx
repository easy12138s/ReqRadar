import { createContext, useContext } from 'react';
import type { AnalysisScope } from '@/utils/analysisContext';
import { globalAnalysisScope, projectAnalysisScope } from '@/utils/analysisContext';

const AnalysisScopeContext = createContext<AnalysisScope>(globalAnalysisScope());

export function AnalysisScopeProvider({ scope, children }: { scope: AnalysisScope; children: React.ReactNode }) {
  return <AnalysisScopeContext.Provider value={scope}>{children}</AnalysisScopeContext.Provider>;
}

export function useAnalysisScope(): AnalysisScope {
  return useContext(AnalysisScopeContext);
}

export { globalAnalysisScope, projectAnalysisScope };
