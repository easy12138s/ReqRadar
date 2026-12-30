import { describe, expect, it } from 'vitest';
import { buildBreadcrumbItems } from './routes';

describe('buildBreadcrumbItems', () => {
  it('expresses project object hierarchy without global nav duplication', () => {
    expect(buildBreadcrumbItems('/projects/p-1', { projectName: '医保项目' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/cognition/structure/modules/m-1', { projectName: '医保项目' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
      { label: '认知', to: '/projects/p-1/cognition' },
      { label: '模块详情' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/cognition/knowledge', { projectName: '医保项目' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
      { label: '认知', to: '/projects/p-1/cognition' },
      { label: '知识' },
    ]);
  });

  it('builds project analysis breadcrumbs with session title and report leaf', () => {
    expect(buildBreadcrumbItems('/projects/p-1/analysis', { projectName: '医保项目' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
      { label: '变更分析' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/analysis/s-1/report', { projectName: '医保项目', sessionTitle: '退费改造' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
      { label: '变更分析', to: '/projects/p-1/analysis' },
      { label: '退费改造', to: '/projects/p-1/analysis/s-1' },
      { label: '报告' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/analysis/s-1/process', { projectName: '医保项目', sessionTitle: '退费改造' })).toEqual([
      { label: '医保项目', to: '/projects/p-1' },
      { label: '变更分析', to: '/projects/p-1/analysis' },
      { label: '退费改造', to: '/projects/p-1/analysis/s-1' },
      { label: '过程' },
    ]);
  });

  it('keeps global analysis and requirement library breadcrumbs compact', () => {
    expect(buildBreadcrumbItems('/analysis/new')).toEqual([
      { label: '分析中心', to: '/analysis' },
      { label: '新建分析' },
    ]);
    expect(buildBreadcrumbItems('/sessions/s-1/report', { sessionTitle: '退费改造' })).toEqual([
      { label: '分析中心', to: '/analysis' },
      { label: '退费改造', to: '/sessions/s-1' },
      { label: '报告' },
    ]);
    expect(buildBreadcrumbItems('/requirements/p-1/12')).toEqual([
      { label: '需求库', to: '/requirements?projectId=p-1' },
      { label: '需求详情' },
    ]);
  });

  it('labels system settings sections including ops', () => {
    expect(buildBreadcrumbItems('/settings/ops')).toEqual([
      { label: '系统设置', to: '/settings/general' },
      { label: '系统运维' },
    ]);
  });
});
