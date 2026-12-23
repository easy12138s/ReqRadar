import type { QueryClient } from '@tanstack/react-query';

/**
 * 统一失效项目知识域相关查询，避免各页面遗漏概览/图谱/审计/待审等缓存。
 * 使用数组前缀精确匹配各查询 key，兼容带筛选参数的 queryKey。
 */
export function invalidateProjectKnowledge(queryClient: QueryClient, projectId?: string): void {
  const prefixes = [
    'knowledge',
    'knowledge-overview',
    'knowledge-pending',
    'knowledge-graph',
    'knowledge-graph-tree',
    'knowledge-audit',
    'knowledge-reindex',
    'knowledge-outbox',
    'knowledge-detail',
    'knowledge-batch',
    'knowledge-search',
    'knowledge-subgraph',
    'project-knowledge',
  ];
  for (const prefix of prefixes) {
    void queryClient.invalidateQueries({
      queryKey: projectId ? [prefix, projectId] : [prefix],
    });
  }
  // 跨项目的最近更新/热点与项目列表统计
  void queryClient.invalidateQueries({ queryKey: ['knowledge'] });
  void queryClient.invalidateQueries({ queryKey: ['projects'] });
  if (!projectId) {
    for (const prefix of prefixes) {
      void queryClient.invalidateQueries({ queryKey: [prefix] });
    }
  }
}
