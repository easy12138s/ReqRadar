import { describe, expect, it } from 'vitest';
import { analysisPaths, globalAnalysisScope, projectAnalysisScope } from './analysisContext';

describe('analysisPaths', () => {
  it('builds global analysis paths', () => {
    const paths = analysisPaths(globalAnalysisScope());
    expect(paths.list).toBe('/analysis');
    expect(paths.new).toBe('/analysis/new');
    expect(paths.detail('s-1')).toBe('/sessions/s-1');
    expect(paths.process('s-1')).toBe('/sessions/s-1/process');
    expect(paths.report('s-1')).toBe('/sessions/s-1/report');
    expect(paths.events('s-1')).toBe('/sessions/s-1/events');
    expect(paths.checkpoints('s-1')).toBe('/sessions/s-1/checkpoints');
  });

  it('builds project-bound analysis paths', () => {
    const paths = analysisPaths(projectAnalysisScope('p-1'));
    expect(paths.list).toBe('/projects/p-1/analysis');
    expect(paths.new).toBe('/projects/p-1/analysis/new');
    expect(paths.detail('s-1')).toBe('/projects/p-1/analysis/s-1');
    expect(paths.process('s-1')).toBe('/projects/p-1/analysis/s-1/process');
    expect(paths.report('s-1')).toBe('/projects/p-1/analysis/s-1/report');
    expect(paths.events('s-1')).toBe('/projects/p-1/analysis/s-1/events');
    expect(paths.checkpoints('s-1')).toBe('/projects/p-1/analysis/s-1/checkpoints');
  });
});
