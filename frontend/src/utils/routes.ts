import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';

export const SETTINGS_SECTIONS = [
  { key: 'general', label: '基础配置', path: '/settings/general' },
  { key: 'llm', label: '模型与 LLM', path: '/settings/llm' },
  { key: 'integrations', label: '平台与 Agent 集成', path: '/settings/integrations' },
  { key: 'ops', label: '系统运维', path: '/settings/ops', adminOnly: true },
  { key: 'audit', label: '审计与安全', path: '/settings/audit' },
] as const;

export const PROJECT_SETTINGS_SECTIONS = [
  { key: 'general', label: '通用', path: 'general' },
  { key: 'danger', label: '危险区', path: 'danger' },
] as const;

export function projectStatusLabel(status: string | null | undefined): string {
  const map: Record<string, string> = {
    ready: '就绪',
    creating: '创建中',
    indexing: '索引中',
    archived: '已归档',
    stale: '已过期',
    error: '异常',
    failed: '异常',
  };
  return status ? map[status] ?? status : '—';
}

export function sessionStatusLabel(status: string | null | undefined): string {
  if (!status) return '—';
  return sessionStatusConfig[status as SessionStatus]?.label ?? status;
}

export function sourceTypeLabel(type: string | null | undefined): string {
  const map: Record<string, string> = {
    git: 'Git 仓库',
    local: '本地目录',
    upload: '压缩包上传',
    document: '文档资料',
    empty: '暂不接入',
  };
  return type ? map[type] ?? type : '—';
}

export function indexStatusLabel(status: string | null | undefined): string {
  const map: Record<string, string> = {
    ready: '已就绪',
    indexing: '索引中',
    partial: '部分就绪',
    stale: '已过期',
    failed: '索引异常',
    missing: '未建立',
    unknown: '未知',
  };
  return status ? map[status] ?? status : '—';
}

export interface BreadcrumbItem {
  label: string;
  to?: string;
}

interface BreadcrumbContext {
  projectName?: string;
  sessionTitle?: string;
}

const SETTINGS_SUBPAGE_LABELS: Record<string, string> = {
  general: '基础配置',
  llm: '模型与 LLM',
  integrations: '平台与 Agent 集成',
  ops: '系统运维',
  audit: '审计与安全',
};

const COGNITION_SUBPAGE_LABELS: Record<string, string> = {
  structure: '结构与关系',
  knowledge: '知识',
  history: '历史',
  modules: '模块详情',
  nodes: '节点详情',
};

const PROJECT_SETTINGS_LABELS: Record<string, string> = {
  general: '通用',
  danger: '危险区',
};

/** 路由元数据面包屑：只表达当前页面对象层级，不重复完整导航路径。 */
export function buildBreadcrumbItems(pathname: string, ctx: BreadcrumbContext = {}): BreadcrumbItem[] {
  const segments = pathname.split('/').filter(Boolean);
  if (segments.length === 0) return [{ label: '工作台', to: '/dashboard' }];
  const root = segments[0];
  if (root === 'dashboard') return [{ label: '工作台' }];
  if (root === 'projects') {
    if (segments[1] === 'new') return [{ label: '项目', to: '/projects' }, { label: '新建项目' }];
    if (segments.length === 1) return [{ label: '项目' }];
    const projectId = segments[1];
    const projectLabel = ctx.projectName?.trim() || '项目详情';
    const projectRoot = `/projects/${projectId}`;
    const items: BreadcrumbItem[] = [{ label: projectLabel, to: projectRoot }];
    const sub = segments[2];
    if (!sub) return [{ label: projectLabel, to: projectRoot }];
    if (sub === 'cognition') {
      const cSub = segments[3] ?? '';
      if (!cSub) return [...items, { label: '认知' }];
      if (cSub === 'structure' && segments[4] === 'modules' && segments[5]) {
        return [...items, { label: '认知', to: `${projectRoot}/cognition` }, { label: '模块详情' }];
      }
      if (cSub === 'nodes' && segments[4]) {
        return [...items, { label: '认知', to: `${projectRoot}/cognition` }, { label: '节点详情' }];
      }
      if (cSub === 'structure' && segments[4]) return [...items, { label: '认知', to: `${projectRoot}/cognition` }, { label: '结构与关系' }];
      return [...items, { label: '认知', to: `${projectRoot}/cognition` }, { label: COGNITION_SUBPAGE_LABELS[cSub] ?? '认知' }];
    }
    if (sub === 'analysis') {
      const aSub = segments[3] ?? '';
      const sessionTitle = ctx.sessionTitle?.trim() || '会话详情';
      const analysisBase = `${projectRoot}/analysis`;
      if (!aSub) return [...items, { label: '变更分析' }];
      if (aSub === 'new') return [...items, { label: '变更分析', to: analysisBase }, { label: '新建分析' }];
      const detailItems: BreadcrumbItem[] = [
        ...items,
        { label: '变更分析', to: analysisBase },
        { label: sessionTitle, to: `${analysisBase}/${aSub}` },
      ];
      const leaf = segments[4];
      if (leaf === 'report') return [...detailItems, { label: '报告' }];
      if (leaf === 'process') return [...detailItems, { label: '过程' }];
      if (leaf === 'events') return [...detailItems, { label: '事件流' }];
      if (leaf === 'checkpoints') return [...detailItems, { label: '检查点' }];
      return detailItems;
    }
    if (sub === 'sources') return [...items, { label: '数据源' }];
    if (sub === 'evaluation') return [...items, { label: '评测与验证' }];
    if (sub === 'settings') {
      const sSub = segments[3] ?? 'general';
      return [...items, { label: '项目设置', to: `${projectRoot}/settings/general` }, { label: PROJECT_SETTINGS_LABELS[sSub] ?? '通用' }];
    }
    return [...items, { label: '项目' }];
  }
  if (root === 'sessions') {
    const sessionId = segments[1];
    const title = ctx.sessionTitle?.trim() || '会话详情';
    if (!sessionId) return [{ label: '分析中心', to: '/analysis' }];
    const items: BreadcrumbItem[] = [
      { label: '分析中心', to: '/analysis' },
      { label: title, to: `/sessions/${sessionId}` },
    ];
    const sub = segments[2];
    if (!sub) return items;
    if (sub === 'events') return [...items, { label: '事件流' }];
    if (sub === 'checkpoints') return [...items, { label: '检查点' }];
    if (sub === 'report') return [...items, { label: '报告' }];
    return items;
  }
  if (root === 'requirements') {
    if (segments.length === 1) return [{ label: '需求库' }];
    return [{ label: '需求库', to: `/requirements?projectId=${segments[1]}` }, { label: '需求详情' }];
  }
  if (root === 'analysis') {
    if (segments[1] === 'new') return [{ label: '分析中心', to: '/analysis' }, { label: '新建分析' }];
    return [{ label: '分析中心' }];
  }
  if (root === 'search') return [{ label: '全局搜索' }];
  if (root === 'settings') {
    if (segments.length === 1) return [{ label: '系统设置', to: '/settings/general' }, { label: '基础配置' }];
    const section = segments[1];
    return [
      { label: '系统设置', to: '/settings/general' },
      { label: SETTINGS_SUBPAGE_LABELS[section] ?? '基础配置' },
    ];
  }
  return [{ label: '工作台', to: '/dashboard' }];
}

/** 保持原 query/hash 拼接目标地址。 */
export function withSearchAndHash(path: string, search: string, hash: string): string {
  return `${path}${search}${hash}`;
}
