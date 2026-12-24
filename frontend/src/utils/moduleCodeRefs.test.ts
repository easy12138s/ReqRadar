import { describe, expect, it } from 'vitest';
import type { KnowledgeEntry } from '@/types/knowledge';
import { buildModuleSource, moduleCodeRefsOf } from '@/utils/moduleCodeRefs';

function entry(): KnowledgeEntry {
  return {
    knowledge_id: 'm1',
    project_id: 'p-1',
    knowledge_type: 'ModuleProfile',
    node_type: 'ModuleProfile',
    topic: 'auth',
    title: 'auth',
    content: '认证模块',
    confidence: 0.9,
    freshness: 'active',
    evidence_ids: [],
    source: {
      origin: 'user',
      repo: 'keep-me',
      code_ref: {
        source_id: 'repo:p-1',
        file_path: 'legacy.py',
        symbol_kind: 'file',
        repo_revision: 'rev-legacy',
      },
      code_refs: [
        {
          source_id: 'repo:p-1',
          file_path: 'src/auth',
          symbol_kind: 'directory',
          repo_revision: 'abc123',
          qualified_name: 'auth.module',
          line_start: 10,
          line_end: 20,
        },
      ],
    },
    created_at: '2026-12-23T00:00:00+00:00',
    updated_at: '2026-12-23T00:00:00+00:00',
  };
}

describe('module code refs editing', () => {
  it('keeps full code_ref metadata when opening editor', () => {
    const refs = moduleCodeRefsOf(entry());
    expect(refs).toHaveLength(2);
    expect(refs[0]).toMatchObject({
      source_id: 'repo:p-1',
      file_path: 'src/auth',
      symbol_kind: 'directory',
      repo_revision: 'abc123',
      qualified_name: 'auth.module',
      line_start: 10,
      line_end: 20,
    });
  });

  it('preserves metadata and existing source_id when updating an editable field', () => {
    const refs = moduleCodeRefsOf(entry()).map((ref, idx) =>
      idx === 0 ? { ...ref, file_path: 'src/auth/login' } : ref,
    );
    const source = buildModuleSource('p-1', entry(), refs);
    expect(source.repo).toBe('keep-me');
    expect(source.origin).toBe('user');
    expect(source).not.toHaveProperty('code_ref');
    expect(source.code_refs).toEqual([
      {
        source_id: 'repo:p-1',
        file_path: 'src/auth/login',
        symbol_kind: 'directory',
        repo_revision: 'abc123',
        qualified_name: 'auth.module',
        line_start: 10,
        line_end: 20,
      },
      {
        source_id: 'repo:p-1',
        file_path: 'legacy.py',
        symbol_kind: 'file',
        repo_revision: 'rev-legacy',
      },
    ]);
  });

  it('writes explicit empty code_refs when all refs are removed', () => {
    const source = buildModuleSource('p-1', entry(), []);
    expect(source.code_refs).toEqual([]);
    expect(source).not.toHaveProperty('code_ref');
  });

  it('assigns repo source_id for newly added refs', () => {
    const source = buildModuleSource('p-2', null, [
      { file_path: ' src/pay ', symbol_kind: 'module' },
    ]);
    expect(source.code_refs).toEqual([
      { source_id: 'repo:p-2', file_path: 'src/pay', symbol_kind: 'module' },
    ]);
  });
});
