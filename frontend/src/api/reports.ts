import client from './client';

export interface ReportTaskResponse {
  task_id: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  output_uri?: string;
  content?: string;
  error?: string;
  created_at: string;
  completed_at?: string;
}

export async function generateReport(sessionId: string, templateId?: string, outputFormat = 'markdown'): Promise<{ task_id: string }> {
  const { data } = await client.post('/reports/generate', {
    session_id: sessionId,
    template_id: templateId,
    output_format: outputFormat,
  });
  return data;
}

export async function getReportStatus(taskId: string): Promise<ReportTaskResponse> {
  const { data } = await client.get<ReportTaskResponse>(`/reports/${taskId}/status`);
  return data;
}
