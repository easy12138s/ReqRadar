import { describe, expect, it } from 'vitest';
import {
  freshnessConfig,
  knowledgeTypeConfig,
} from '@/constants/statusMappings';
import type { FreshnessStatus, KnowledgeType } from '@/types/knowledge';

describe('knowledge status mappings', () => {
  it('covers all canonical knowledge types', () => {
    const types: KnowledgeType[] = [
      'ProjectProfile',
      'Requirement',
      'ModuleProfile',
      'Constraint',
      'Glossary',
      'Risk',
      'Incident',
      'Decision',
      'CodeSnippet',
      'Solution',
      'DesignIntent',
      'Pitfall',
    ];
    for (const type of types) {
      expect(knowledgeTypeConfig[type]).toBeDefined();
      expect(knowledgeTypeConfig[type].label).toBeTruthy();
      expect(knowledgeTypeConfig[type].color).toMatch(/^(#|var\()/);
    }
  });

  it('covers all freshness statuses', () => {
    const statuses: FreshnessStatus[] = [
      'active',
      'stale',
      'conflicted',
      'deprecated',
      'superseded',
    ];
    for (const status of statuses) {
      expect(freshnessConfig[status]).toBeDefined();
      expect(freshnessConfig[status].label).toBeTruthy();
    }
  });
});
