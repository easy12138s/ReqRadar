import { sessionStatusConfig } from '@/constants/statusMappings';
import type { SessionStatus } from '@/types/session';

export const SETTINGS_SECTIONS = [
  { key: 'general', label: '基础配置', path: '/settings/general' },
  { key: 'llm', label: '模型与 LLM', path: '/settings/llm' },
  { key: 'integrations', label: '平台与 Agent 集成', path: '/settings/integrations' },
  { key: 'audit', label: '审计与安全', path: '/settings/audit' },
] as const;

export const PROJECT_SETTINGS_SECTIONS = [
  { key: 'general', label: '通用', path: 'general' },
  { key: 'evaluation', label: '评测与验证', path: 'evaluation' },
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

const PROJECT_SUBPAGE_LABELS: Record<string, string> = {
  cognition: '项目认知',
  analysis: '分析',
  knowledge: '知识库',
  sources: '数据源',
  evaluation: '评测与验证',
  settings: '项目设置',
  activity: '项目认知',
};

const COGNITION_SUBPAGE_LABELS: Record<string, string> = {
  blueprint: '画像蓝图',
  graph: '关系图谱',
  modules: '模块与代码',
  evolution: '演进',
  profile: '画像蓝图',
  domain: '业务领域',
  architecture: '架构',
  data: '数据与集成',
  governance: '工程治理',
  runtime: '运行与演进',
};

const KNOWLEDGE_SUBPAGE_LABELS: Record<string, string> = {
  assets: '知识资产',
  entries: '知识资产',
  manage: '知识资产',
  pending: '待审批',
  audit: '变更记录',
  quality: '质量维护',
  ops: '质量维护',
  graph: '关系图谱',
};

const SETTINGS_SUBPAGE_LABELS: Record<string, string> = {
  general: '基础配置',
  llm: '模型与 LLM',
  integrations: '平台与 Agent 集成',
  audit: '审计与安全',
  mcp: '平台与 Agent 集成',
};

/** 路由元数据面包屑：可点击、最多 4 段、覆盖 evaluation / settings / project 子页。 */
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
    const items: BreadcrumbItem[] = [
      { label: '项目', to: '/projects' },
      { label: projectLabel, to: `/projects/${projectId}` },
    ];
    const sub = segments[2];
    if (!sub) return [{ label: '项目', to: '/projects' }, { label: projectLabel }];
    if (sub === 'profile') return [...items, { label: '画像蓝图' }];
    if (sub === 'activity') return [...items, { label: '演进' }];
    const subLabel = PROJECT_SUBPAGE_LABELS[sub] ?? '项目';
    const subPath = `/projects/${projectId}/${sub}`;
    if (sub === 'cognition') {
      const cSub = segments[3] ?? '';
      if (!cSub) return [...items, { label: '项目认知' }];
      const cLabel = COGNITION_SUBPAGE_LABELS[cSub] ?? '项目认知';
      if (cSub === 'modules' && segments[4]) {
        return [...items, { label: '项目认知', to: subPath }, { label: cLabel, to: `${subPath}/modules` }, { label: '模块详情' }];
      }
      return [...items, { label: '项目认知', to: subPath }, { label: cLabel }];
    }
    if (sub === 'knowledge') {
      const kSub = segments[3] ?? '';
      if (!kSub) return [...items, { label: '知识库', to: subPath }, { label: '知识资产' }];
      return [...items, { label: '知识库', to: subPath }, { label: KNOWLEDGE_SUBPAGE_LABELS[kSub] ?? '知识库' }];
    }
    if (sub === 'settings') {
      const sSub = segments[3] ?? 'general';
      const sLabel = { general: '通用', evaluation: '评测与验证', danger: '危险区' }[sSub] ?? '通用';
      return [...items, { label: '项目设置', to: `${subPath}/general` }, { label: sLabel }];
    }
    return [...items, { label: subLabel }];
  }
  if (root === 'sessions') {
    const sessionId = segments[1];
    const title = ctx.sessionTitle?.trim() || '会话';
    const items: BreadcrumbItem[] = [
      { label: '分析', to: '/analysis' },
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
    if (segments.length === 1) return [{ label: '需求' }];
    return [{ label: '需求', to: `/requirements?projectId=${segments[1]}` }, { label: '需求详情' }];
  }
  if (root === 'analysis') {
    if (segments[1] === 'new') return [{ label: '分析', to: '/analysis' }, { label: '新建分析' }];
    return [{ label: '分析' }];
  }
  if (root === 'search') return [{ label: '全局搜索' }];
  if (root === 'settings') {
    if (segments.length === 1) return [{ label: '系统设置', to: '/settings/general' }, { label: '基础配置' }];
    const section = segments[1];
    if (section === 'mcp') return [{ label: '系统设置', to: '/settings/general' }, { label: '平台与 Agent 集成' }];
    return [
      { label: '系统设置', to: '/settings/general' },
      { label: SETTINGS_SUBPAGE_LABELS[section] ?? '基础配置' },
    ];
  }
  if (root === 'integrations') return [{ label: '系统设置', to: '/settings/general' }, { label: '平台与 Agent 集成' }];
  return [{ label: '工作台', to: '/dashboard' }];
}

/** 保持原 query/hash 拼接目标地址。 */
export function withSearchAndHash(path: string, search: string, hash: string): string {
  return `${path}${search}${hash}`;
}
