import type { ReactNode } from 'react';
import { useParams } from 'react-router-dom';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Spin, Empty, message } from 'antd';
import {
  Sparkles, Server, Layout, Database, Cloud, ShieldCheck,
  AlertTriangle, BookOpen, BookMarked, Activity, CheckCircle2, AlertCircle,
} from 'lucide-react';
import { getProject, getProjectProfile, scanProjectProfile } from '@/api/projects';
import PageHeader from '@/components/ui/PageHeader';
import Button from '@/components/ui/Button';
import { formatNumber } from '@/utils/format';

/* ===================== profile_data 防御性解析 ===================== */

/**
 * profile_data 后端结构未严格定义，统一以 Record<string, unknown> 接收。
 * 以下 helper 在渲染前做类型守卫与缺省值兜底，避免后端字段缺失时页面崩溃。
 */

interface TechStackGroup {
  category: string;
  items: string[];
}

interface ModuleInfo {
  name: string;
  status: string;
  code_path: string;
  description: string;
  knowledge_count: number;
}

interface ConstraintInfo {
  text: string;
  source: string;
}

interface HealthInfo {
  total: number;
  active: number;
  historical: number;
  stale: number;
  conflicted: number;
  score: number;
}

/** 将未知值转为字符串数组，过滤非字符串项 */
function toStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((v): v is string => typeof v === 'string');
}

/** 安全取对象字段 */
function getField(obj: Record<string, unknown> | null | undefined, key: string): unknown {
  if (!obj || typeof obj !== 'object') return undefined;
  return (obj as Record<string, unknown>)[key];
}

/** 安全取字符串字段 */
function getStringField(obj: Record<string, unknown> | null | undefined, key: string): string {
  const v = getField(obj, key);
  return typeof v === 'string' ? v : '';
}

/** 安全取数字字段 */
function getNumberField(obj: Record<string, unknown> | null | undefined, key: string): number {
  const v = getField(obj, key);
  return typeof v === 'number' && !Number.isNaN(v) ? v : 0;
}

/** 解析技术栈：兼容对象形式 {backend:[],frontend:[],...} 与数组形式 [{category,name}] */
function parseTechStack(profile: Record<string, unknown> | null): TechStackGroup[] {
  const raw = getField(profile, 'tech_stack');
  const categoryLabels: Record<string, string> = {
    backend: 'Backend',
    frontend: 'Frontend',
    database: 'Database',
    infra: 'Infra',
  };

  // 形式 1：对象 { backend: [...], frontend: [...] }
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const obj = raw as Record<string, unknown>;
    return Object.entries(obj).map(([key, val]) => ({
      category: categoryLabels[key] ?? key.charAt(0).toUpperCase() + key.slice(1),
      items: toStringArray(val),
    })).filter((g) => g.items.length > 0);
  }

  // 形式 2：数组 [{ category, name }]
  if (Array.isArray(raw)) {
    const groups = new Map<string, string[]>();
    raw.forEach((item) => {
      if (!item || typeof item !== 'object') return;
      const rec = item as Record<string, unknown>;
      const cat = String(rec.category ?? rec.type ?? 'Other');
      const name = String(rec.name ?? rec.tech ?? '').trim();
      if (!name) return;
      const key = cat.toLowerCase();
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)?.push(name);
    });
    return Array.from(groups.entries()).map(([key, items]) => ({
      category: categoryLabels[key] ?? (key.charAt(0).toUpperCase() + key.slice(1)),
      items,
    }));
  }

  return [];
}

/** 解析模块结构列表 */
function parseModules(profile: Record<string, unknown> | null): ModuleInfo[] {
  const raw = getField(profile, 'modules');
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const rec = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>;
    return {
      name: getStringField(rec, 'name'),
      status: getStringField(rec, 'status') || 'unknown',
      code_path: getStringField(rec, 'code_path') || getStringField(rec, 'path'),
      description: getStringField(rec, 'description'),
      knowledge_count: getNumberField(rec, 'knowledge_count'),
    };
  }).filter((m) => m.name);
}

/** 解析架构约束列表 */
function parseConstraints(profile: Record<string, unknown> | null): ConstraintInfo[] {
  const raw = getField(profile, 'constraints');
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const rec = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>;
    // 兼容 text/description 与 source/origin 两种字段命名
    return {
      text: getStringField(rec, 'text') || getStringField(rec, 'description'),
      source: getStringField(rec, 'source') || getStringField(rec, 'origin'),
    };
  }).filter((c) => c.text);
}

/** 解析知识健康度统计（来自 GET /profile 的 derived.health） */
function parseHealth(rawHealth: unknown): HealthInfo {
  const rec = (rawHealth && typeof rawHealth === 'object' ? rawHealth : {}) as Record<string, unknown>;
  return {
    total: getNumberField(rec, 'total'),
    active: getNumberField(rec, 'active'),
    historical: getNumberField(rec, 'historical'),
    stale: getNumberField(rec, 'stale'),
    conflicted: getNumberField(rec, 'conflicted'),
    score: getNumberField(rec, 'score'),
  };
}

/** 计算画像完整度估算（0-100）：扫描产物为主，仅有知识画像时按知识画像字段估算 */
function computeCompleteness(
  profile: Record<string, unknown> | null,
  knowledgeProfile?: Record<string, unknown> | null,
): number {
  if (!profile) {
    if (!knowledgeProfile) return 0;
    const props = (knowledgeProfile.properties && typeof knowledgeProfile.properties === 'object'
      ? (knowledgeProfile.properties as Record<string, unknown>)
      : {});
    const keys = ['name', 'description', 'tech_stack', 'architecture'];
    const filled = keys.filter((k) => {
      const v = getField(props, k);
      if (Array.isArray(v)) return v.length > 0;
      if (v && typeof v === 'object') return Object.keys(v).length > 0;
      return v !== undefined && v !== null && v !== '';
    }).length;
    return Math.round((filled / keys.length) * 100);
  }
  const keys = ['tech_stack', 'modules', 'constraints'];
  const filled = keys.filter((k) => {
    const v = getField(profile, k);
    if (Array.isArray(v)) return v.length > 0;
    if (v && typeof v === 'object') return Object.keys(v).length > 0;
    return v !== undefined && v !== null;
  }).length;
  const total = keys.length + (knowledgeProfile ? 1 : 0);
  const score = filled + (knowledgeProfile ? 1 : 0);
  return Math.round((score / total) * 100);
}

/* ===================== 子组件 ===================== */

interface SectionCardProps {
  title: string;
  icon: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
}

/** 通用区块卡片：标题 + 图标 + 内容 */
function SectionCard({ title, icon, extra, children }: SectionCardProps) {
  return (
    <section
      style={{
        background: 'var(--color-surface)',
        border: '1px solid var(--color-border)',
        borderRadius: 'var(--radius-md)',
        padding: '20px',
      }}
    >
      <header style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          <span style={{ color: 'var(--color-text-secondary)', display: 'inline-flex' }}>{icon}</span>
          <h2 style={{ fontSize: 'var(--text-base)', fontWeight: 600, color: 'var(--color-text-primary)', margin: 0 }}>
            {title}
          </h2>
        </div>
        {extra}
      </header>
      {children}
    </section>
  );
}

/** 空状态提示：用于卡片内字段缺失 */
function EmptyHint({ text }: { text: string }) {
  return (
    <div style={{ padding: '24px 0', textAlign: 'center' }}>
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={text} />
    </div>
  );
}

/** 技术栈分类的图标映射 */
function getCategoryIcon(category: string): ReactNode {
  const key = category.toLowerCase();
  if (key.includes('back')) return <Server size={14} />;
  if (key.includes('front')) return <Layout size={14} />;
  if (key.includes('data')) return <Database size={14} />;
  if (key.includes('infra')) return <Cloud size={14} />;
  return <Server size={14} />;
}

/** 技术栈卡片：按分类显示 tech-pill 标签 */
function TechStackCard({ groups }: { groups: TechStackGroup[] }) {
  return (
    <SectionCard title="技术栈" icon={<Server size={16} />}>
      {groups.length === 0 ? (
        <EmptyHint text="暂无技术栈信息" />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          {groups.map((g) => (
            <div key={g.category}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '8px' }}>
                <span style={{ color: 'var(--color-text-tertiary)', display: 'inline-flex' }}>
                  {getCategoryIcon(g.category)}
                </span>
                <span style={{ fontSize: 'var(--text-xs)', fontWeight: 600, color: 'var(--color-text-secondary)', textTransform: 'uppercase', letterSpacing: 'var(--tracking-wide)' }}>
                  {g.category}
                </span>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
                {g.items.map((tech) => (
                  <span
                    key={tech}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      padding: '3px 10px',
                      fontSize: 'var(--text-xs)',
                      fontFamily: 'var(--font-mono)',
                      color: 'var(--color-text-primary)',
                      background: 'var(--color-bg-secondary)',
                      border: '1px solid var(--color-border-light)',
                      borderRadius: 'var(--radius-sm)',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {tech}
                  </span>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </SectionCard>
  );
}

/** 模块状态点颜色映射 */
function getModuleStatusColor(status: string): string {
  const s = status.toLowerCase();
  if (s.includes('active') || s.includes('stable') || s.includes('healthy')) return 'var(--state-success)';
  if (s.includes('deprecat') || s.includes('stale')) return 'var(--state-warning)';
  if (s.includes('error') || s.includes('broken')) return 'var(--state-error)';
  return 'var(--color-text-quaternary)';
}

/** 模块结构卡片：3 列网格 */
function ModuleStructureCard({ modules }: { modules: ModuleInfo[] }) {
  return (
    <SectionCard title="模块结构" icon={<Layout size={16} />}>
      {modules.length === 0 ? (
        <EmptyHint text="暂无模块结构信息" />
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: '12px' }}>
          {modules.map((m) => (
            <div
              key={m.name}
              style={{
                background: 'var(--color-bg)',
                border: '1px solid var(--color-border-light)',
                borderRadius: 'var(--radius-md)',
                padding: '14px',
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
                minWidth: 0,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                <span
                  title={m.status}
                  style={{
                    width: 8,
                    height: 8,
                    borderRadius: '50%',
                    background: getModuleStatusColor(m.status),
                    flexShrink: 0,
                  }}
                />
                <span
                  style={{
                    fontSize: 'var(--text-sm)',
                    fontWeight: 600,
                    color: 'var(--color-text-primary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    minWidth: 0,
                  }}
                  title={m.name}
                >
                  {m.name}
                </span>
              </div>
              {m.code_path && (
                <code
                  title={m.code_path}
                  style={{
                    fontSize: 'var(--text-xs)',
                    fontFamily: 'var(--font-mono)',
                    color: 'var(--color-text-tertiary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {m.code_path}
                </code>
              )}
              {m.description && (
                <p
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--color-text-tertiary)',
                    margin: 0,
                    lineHeight: 'var(--leading-relaxed)',
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                    minHeight: '28px',
                  }}
                >
                  {m.description}
                </p>
              )}
              <div style={{ display: 'flex', alignItems: 'center', gap: '4px', marginTop: 'auto' }}>
                <BookOpen size={12} style={{ color: 'var(--color-text-quaternary)' }} />
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
                  {formatNumber(m.knowledge_count)} 条知识
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </SectionCard>
  );
}

/** 架构约束卡片：图标 + 文本 + 来源 */
function ConstraintsCard({ constraints }: { constraints: ConstraintInfo[] }) {
  return (
    <SectionCard title="架构约束" icon={<ShieldCheck size={16} />}>
      {constraints.length === 0 ? (
        <EmptyHint text="暂无架构约束信息" />
      ) : (
        <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '12px' }}>
          {constraints.map((c, idx) => (
            <li
              key={`${c.text.slice(0, 16)}-${idx}`}
              style={{
                display: 'flex',
                alignItems: 'flex-start',
                gap: '10px',
                paddingBottom: '12px',
                borderBottom: idx === constraints.length - 1 ? 'none' : '1px solid var(--color-divider)',
              }}
            >
              <AlertCircle size={14} style={{ color: 'var(--rr-accent)', flexShrink: 0, marginTop: '2px' }} />
              <div style={{ flex: 1, minWidth: 0 }}>
                <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 'var(--leading-relaxed)' }}>
                  {c.text}
                </p>
                {c.source && (
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-quaternary)' }}>
                    来源：{c.source}
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </SectionCard>
  );
}

/** 健康度统计单项 */
function HealthStat({ icon, label, value, color }: { icon: ReactNode; label: string; value: number; color: string }) {
  return (
    <div
      style={{
        background: 'var(--color-bg)',
        border: '1px solid var(--color-border-light)',
        borderRadius: 'var(--radius-md)',
        padding: '12px 14px',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', marginBottom: '6px' }}>
        <span style={{ color, display: 'inline-flex' }}>{icon}</span>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>{label}</span>
      </div>
      <div style={{ fontSize: 'var(--text-xl)', fontWeight: 600, color: 'var(--color-text-primary)', fontFamily: 'var(--font-mono)' }}>
        {formatNumber(value)}
      </div>
    </div>
  );
}

/** 知识健康度卡片：5 项统计 + 进度条 */
function HealthCard({ health }: { health: HealthInfo }) {
  const score = Math.max(0, Math.min(100, health.score));
  const scoreColor = score >= 80 ? 'var(--state-success)' : score >= 50 ? 'var(--state-warning)' : 'var(--state-error)';

  return (
    <SectionCard title="知识健康度" icon={<Activity size={16} />}>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, 1fr)', gap: '10px', marginBottom: '16px' }}>
        <HealthStat icon={<BookOpen size={12} />} label="总条目" value={health.total} color="var(--color-text-secondary)" />
        <HealthStat icon={<CheckCircle2 size={12} />} label="活跃" value={health.active} color="var(--state-success)" />
        <HealthStat icon={<Database size={12} />} label="历史" value={health.historical} color="var(--state-info)" />
        <HealthStat icon={<AlertCircle size={12} />} label="过期" value={health.stale} color="var(--state-error)" />
        <HealthStat icon={<AlertTriangle size={12} />} label="冲突" value={health.conflicted} color="var(--state-warning)" />
      </div>
      <div>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>健康度评分</span>
          <span style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: scoreColor, fontFamily: 'var(--font-mono)' }}>
            {score}%
          </span>
        </div>
        <div
          style={{
            height: '8px',
            background: 'var(--color-bg-tertiary)',
            borderRadius: '9999px',
            overflow: 'hidden',
          }}
        >
          <div
            style={{
              height: '100%',
              width: `${score}%`,
              background: scoreColor,
              borderRadius: '9999px',
              transition: 'width var(--transition-normal)',
            }}
          />
        </div>
      </div>
    </SectionCard>
  );
}

/** 知识画像卡片：来自 knowledge-service ProjectProfile（长期知识域，走审批） */
function KnowledgeProfileCard({ profile }: { profile: Record<string, unknown> | null | undefined }) {
  if (!profile) {
    return (
      <SectionCard title="知识画像（knowledge-service）" icon={<BookMarked size={16} />}>
        <EmptyHint text="暂无已审批的项目知识画像（可通过知识库“AI 重建”提交候选并审批）" />
      </SectionCard>
    );
  }
  const props = (profile.properties && typeof profile.properties === 'object'
    ? (profile.properties as Record<string, unknown>)
    : {});
  const title = getStringField(profile, 'topic') || getStringField(profile, 'title') || getStringField(props, 'name') || '项目知识画像';
  const description = getStringField(props, 'description') || getStringField(profile, 'content');
  const architecture = getStringField(props, 'architecture');
  const techGroups = parseTechStack(props);
  return (
    <SectionCard title="知识画像（knowledge-service）" icon={<BookMarked size={16} />}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
          <span style={{ fontSize: 'var(--text-sm)', fontWeight: 600, color: 'var(--color-text-primary)' }}>{title}</span>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            状态 {getStringField(profile, 'status') || 'approved'} · 置信度 {Math.round(getNumberField(profile, 'confidence') * 100)}%
          </span>
        </div>
        {description && (
          <p style={{ margin: 0, fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
            {description}
          </p>
        )}
        {architecture && (
          <p style={{ margin: 0, fontSize: 'var(--text-xs)', color: 'var(--color-text-tertiary)' }}>
            架构：{architecture}
          </p>
        )}
        {techGroups.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
            {techGroups.flatMap((g) => g.items).map((tech) => (
              <span key={tech} style={{ padding: '2px 8px', fontSize: 'var(--text-xs)', fontFamily: 'var(--font-mono)', background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border-light)', borderRadius: 'var(--radius-sm)' }}>
                {tech}
              </span>
            ))}
          </div>
        )}
      </div>
    </SectionCard>
  );
}

/* ===================== 主组件 ===================== */

/**
 * 项目画像页
 * 路由：/projects/:projectId/profile
 * 展示项目的 AI 画像（技术栈、模块结构、架构约束、知识健康度），支持触发 AI 重建
 */
export default function ProjectProfilePage() {
  const { projectId } = useParams<{ projectId: string }>();
  const queryClient = useQueryClient();

  // 获取项目基础信息（用于标题中的项目名）
  const { data: project, isLoading: projectLoading } = useQuery({
    queryKey: ['project', projectId],
    queryFn: () => getProject(projectId!),
    enabled: !!projectId,
  });

  // 获取项目画像
  const {
    data: profileData,
    isLoading: profileLoading,
    isError: profileError,
  } = useQuery({
    queryKey: ['project-profile', projectId],
    queryFn: () => getProjectProfile(projectId!),
    enabled: !!projectId,
  });

  // 重新扫描项目仓库（profile_data 唯一写入路径）
  const scanMutation = useMutation({
    mutationFn: () => scanProjectProfile(projectId!),
    onSuccess: (res) => {
      if (res.warnings && res.warnings.length > 0) {
        message.warning(`项目画像扫描完成（${res.warnings[0]}）`);
      } else {
        message.success('项目画像扫描完成');
      }
      void queryClient.invalidateQueries({ queryKey: ['project-profile', projectId] });
      void queryClient.invalidateQueries({ queryKey: ['project', projectId] });
    },
    onError: (err: unknown) => {
      message.error(err instanceof Error ? err.message : '项目画像扫描失败，请稍后重试');
    },
  });

  if (projectLoading || profileLoading) {
    return (
      <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '400px' }}>
        <Spin size="large" />
      </div>
    );
  }

  const profile = profileData?.scan ?? profileData?.profile_data ?? null;
  const knowledgeProfile = profileData?.knowledge_profile ?? null;
  const completeness = computeCompleteness(profile, knowledgeProfile);
  const completenessColor = completeness >= 80 ? 'var(--state-success)' : completeness >= 50 ? 'var(--state-warning)' : 'var(--state-error)';

  const techStack = parseTechStack(profile);
  const moduleCounts = profileData?.derived?.module_knowledge_counts ?? {};
  const modules = parseModules(profile).map((m) => ({
    ...m,
    knowledge_count: m.knowledge_count || moduleCounts[m.name] || 0,
  }));
  const constraints = parseConstraints(profile);
  const health = parseHealth(profileData?.derived?.health ?? null);

  return (
    <div>
      <PageHeader
        back
        backTo={projectId ? `/projects` : undefined}
        title={project?.name ?? '项目画像'}
        subtitle={project?.description ?? undefined}
        actions={
          <>
            {/* AI 画像完整度徽章 */}
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                padding: '4px 10px',
                fontSize: 'var(--text-xs)',
                fontWeight: 500,
                color: completenessColor,
                background: `${completenessColor}1A`,
                border: `1px solid ${completenessColor}40`,
                borderRadius: '9999px',
                whiteSpace: 'nowrap',
              }}
            >
              <Sparkles size={12} />
              画像完整度 {completeness}%
            </span>
            <Button
              variant="accent"
              size="small"
              icon={<Sparkles size={14} />}
              disabled={scanMutation.isPending}
              onClick={() => scanMutation.mutate()}
            >
              {scanMutation.isPending ? '扫描中...' : '重新扫描'}
            </Button>
          </>
        }
      />

      {profileError ? (
        <div style={emptyBoxStyle}>
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="加载画像数据失败，请稍后重试" />
        </div>
      ) : !profile && !knowledgeProfile ? (
        <div style={emptyBoxStyle}>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <span style={{ color: 'var(--color-text-tertiary)' }}>
                暂无画像数据，点击右上角"重新扫描"生成
              </span>
            }
          />
        </div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          {profile && (
            <>
              <TechStackCard groups={techStack} />
              <ModuleStructureCard modules={modules} />
              <ConstraintsCard constraints={constraints} />
              <HealthCard health={health} />
            </>
          )}
          <KnowledgeProfileCard profile={knowledgeProfile} />
        </div>
      )}
    </div>
  );
}

/* ===================== 共享样式 ===================== */

const emptyBoxStyle = {
  background: 'var(--color-surface)',
  border: '1px solid var(--color-border)',
  borderRadius: 'var(--radius-lg)',
  padding: '48px 0',
  textAlign: 'center',
} as const;
