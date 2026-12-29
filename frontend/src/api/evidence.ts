import client from './client';

/** 证据记录接口（字段与 /api/v2/sessions/:id/evidence 实际返回对齐）。 */
export interface EvidenceItem {
  id?: string;
  evidence_id: string;
  session_id?: string;
  evidence_type: string;
  content: string;
  source_uri?: string | null;
  source?: string | null;
  confidence?: string | null;
  confidence_score?: number | null;
  dimension_refs?: string[] | null;
  status?: string | null;
  observed_at?: string | null;
  created_at?: string | null;
  verified_by?: string | null;
  metadata?: Record<string, unknown> | null;
}

export interface EvidenceListResponse {
  items: EvidenceItem[];
  total?: number;
  limit?: number;
  offset?: number;
}

export async function getSessionEvidence(
  sessionId: string,
  params?: {
    type?: string;
    status?: string;
    dimension?: string;
    min_confidence?: number;
    context_kind?: string;
    limit?: number;
    offset?: number;
  },
): Promise<EvidenceListResponse> {
  const { data } = await client.get<EvidenceListResponse>(`/sessions/${sessionId}/evidence`, { params });
  return data;
}

export const EVIDENCE_PAGE_SIZE = 200;

/** 按后端单页上限分页加载全部证据；S 编号按该数组顺序约定。 */
export async function getAllSessionEvidence(
  sessionId: string,
  params?: Omit<NonNullable<Parameters<typeof getSessionEvidence>[1]>, 'limit' | 'offset'>,
): Promise<EvidenceListResponse> {
  const items: EvidenceItem[] = [];
  let offset = 0;
  let total: number | undefined;
  // shortcut: 单会话证据上限 500 页（100k 条），超过则停止；当前会话证据规模远低于此上限。
  for (let page = 0; page < 500; page += 1) {
    const res = await getSessionEvidence(sessionId, { ...params, limit: EVIDENCE_PAGE_SIZE, offset });
    const pageItems = res.items ?? [];
    items.push(...pageItems);
    if (typeof res.total === 'number') total = res.total;
    if (pageItems.length < EVIDENCE_PAGE_SIZE) break;
    offset += pageItems.length;
  }
  return { items, total: total ?? items.length, limit: items.length, offset: 0 };
}
