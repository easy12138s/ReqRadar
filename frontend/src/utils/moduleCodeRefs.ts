import type { KnowledgeEntry } from '@/types/knowledge';

export interface ModuleCodeRefDraft {
  source_id?: string;
  file_path: string;
  symbol_kind: string;
  repo_revision?: string;
  qualified_name?: string;
  code_module_id?: string;
  line_start?: number;
  line_end?: number;
  [key: string]: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}

/** 读取模块现有 code_ref/code_refs，保留全部元数据（revision/行号/限定名等）。 */
export function moduleCodeRefsOf(entry: KnowledgeEntry | null | undefined): ModuleCodeRefDraft[] {
  const source = isRecord(entry?.source) ? entry.source : {};
  const raw = [
    ...(Array.isArray(source.code_refs) ? source.code_refs : []),
    ...(source.code_ref ? [source.code_ref] : []),
  ].filter(isRecord);
  return raw.map((ref) => ({
    ...ref,
    file_path: String(ref.file_path ?? ''),
    symbol_kind: String(ref.symbol_kind ?? 'file'),
  }));
}

/** 构造模块保存时的 source：只更新 UI 可编辑字段，保留其余 code_ref 元数据并支持清空。 */
export function buildModuleSource(
  projectId: string,
  editing: KnowledgeEntry | null | undefined,
  refs: ModuleCodeRefDraft[],
): Record<string, unknown> {
  const baseSource = isRecord(editing?.source) ? { ...editing.source } : {};
  // 旧的单对象 code_ref 统一迁移到 code_refs，避免源码里同时保留旧引用导致重复/无法清空。
  delete baseSource.code_ref;
  const codeRefs = refs
    .filter((ref) => String(ref.file_path ?? '').trim())
    .map((ref) => ({
      ...ref,
      source_id:
        typeof ref.source_id === 'string' && ref.source_id.trim()
          ? ref.source_id.trim()
          : `repo:${projectId}`,
      file_path: String(ref.file_path).trim(),
      symbol_kind: ref.symbol_kind || 'file',
    }));
  return {
    ...baseSource,
    origin: 'user',
    code_refs: codeRefs,
  };
}
