import { describe, expect, it } from 'vitest';
import { buildBreadcrumbItems } from './routes';

describe('buildBreadcrumbItems', () => {
  it('expresses project object hierarchy with root 项目', () => {
    expect(buildBreadcrumbItems('/projects/p-1', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/cognition/structure', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '认知', to: '/projects/p-1/cognition' },
      { label: '结构与关系' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/cognition/structure/modules/m-1', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '认知', to: '/projects/p-1/cognition' },
      { label: '模块详情' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/cognition/knowledge', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '认知', to: '/projects/p-1/cognition' },
      { label: '知识' },
    ]);
  });

  it('builds compact project analysis breadcrumbs without session title duplication', () => {
    expect(buildBreadcrumbItems('/projects/p-1/analysis', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '变更分析', to: '/projects/p-1/analysis' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/analysis/s-1', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '变更分析', to: '/projects/p-1/analysis' },
      { label: '分析报告' },
    ]);
    expect(buildBreadcrumbItems('/projects/p-1/analysis/s-1/process', { projectName: '云 HIS' })).toEqual([
      { label: '项目', to: '/projects' },
      { label: '云 HIS', to: '/projects/p-1' },
      { label: '变更分析', to: '/projects/p-1/analysis' },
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
      { label: '需求库', to: '/requirements' },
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
