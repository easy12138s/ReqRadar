import client from './client';
import type { CheckpointRecord } from '@/types';

export async function getCheckpoints(sessionId: string, params?: { limit?: number; offset?: number; type?: string }): Promise<{ items: CheckpointRecord[]; total: number }> {
  const { data } = await client.get(`/sessions/${sessionId}/checkpoints`, { params });
  return data;
}

export async function getCheckpointVersion(sessionId: string, version: number): Promise<CheckpointRecord> {
  const { data } = await client.get<CheckpointRecord>(`/sessions/${sessionId}/checkpoints/${version}`);
  return data;
}

export async function restoreCheckpoint(sessionId: string, version: number): Promise<{ message: string }> {
  const { data } = await client.post(`/sessions/${sessionId}/checkpoints/${version}/restore`);
  return data;
}
