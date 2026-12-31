import { describe, expect, it } from 'vitest';
import { analysisPaths } from './analysisContext';

describe('analysisPaths', () => {
  it('builds fixed global analysis paths', () => {
    expect(analysisPaths.list).toBe('/analysis');
    expect(analysisPaths.new).toBe('/analysis/new');
    expect(analysisPaths.detail('s-1')).toBe('/sessions/s-1');
    expect(analysisPaths.process('s-1')).toBe('/sessions/s-1/process');
    expect(analysisPaths.report('s-1')).toBe('/sessions/s-1/report');
    expect(analysisPaths.events('s-1')).toBe('/sessions/s-1/events');
    expect(analysisPaths.checkpoints('s-1')).toBe('/sessions/s-1/checkpoints');
  });
});
