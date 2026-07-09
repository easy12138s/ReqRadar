import client from './client';

export interface ReleaseRecord {
  id: number;
  project_id: string;
  release_code: string;
  version: number;
  title: string;
  content: string;
  status: string;
  published_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export async function listReleases(projectId: string): Promise<{ items: ReleaseRecord[] }> {
  const { data } = await client.get(`/projects/${projectId}/releases`);
  return data;
}

export async function createRelease(projectId: string, req: { release_code: string; version: number; title: string; content: string }): Promise<ReleaseRecord> {
  const { data } = await client.post<ReleaseRecord>('/releases', { ...req, project_id: projectId });
  return data;
}

export async function publishRelease(releaseId: number): Promise<ReleaseRecord> {
  const { data } = await client.post(`/releases/${releaseId}/publish`);
  return data;
}

export async function getReleaseDiff(fromVersion: number, toVersion: number): Promise<{ diff: string[] }> {
  const { data } = await client.get('/releases/diff', { params: { from: fromVersion, to: toVersion } });
  return data;
}

export async function getReleaseChangelog(releaseId: number): Promise<{ items: Array<{ version: string; description: string; created_at: string }> }> {
  const { data } = await client.get(`/releases/${releaseId}/changelog`);
  return data;
}
