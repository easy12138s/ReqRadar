import { lazy, Suspense } from 'react';
import { Routes, Route, Navigate, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { Spin } from 'antd';
import { AuthProvider } from '@/context/AuthContext';
import AuthGuard from '@/components/AuthGuard';
import ProjectGuard from '@/components/ProjectGuard';
import AppLayout from '@/components/AppLayout';
import ErrorBoundary from '@/components/ErrorBoundary';
import { AnalysisScopeProvider } from '@/context/AnalysisContext';
import { globalAnalysisScope, projectAnalysisScope } from '@/utils/analysisContext';
import { withSearchAndHash } from '@/utils/routes';

const LoginPage = lazy(() => import('@/pages/LoginPage'));
const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const EvaluationCenterPage = lazy(() => import('@/pages/EvaluationCenterPage'));
const AnalysisCreatePage = lazy(() => import('@/pages/AnalysisCreatePage'));
const SessionDetailPage = lazy(() => import('@/pages/SessionDetailPage'));
const SessionEventsPage = lazy(() => import('@/pages/SessionEventsPage'));
const ReportPage = lazy(() => import('@/pages/ReportPage'));
const CheckpointsPage = lazy(() => import('@/pages/CheckpointsPage'));
const ProjectsPage = lazy(() => import('@/pages/ProjectsPage'));
const RequirementsPage = lazy(() => import('@/pages/RequirementsPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const SessionListPage = lazy(() => import('@/pages/SessionListPage'));
const SearchResultsPage = lazy(() => import('@/pages/SearchResultsPage'));
const ProjectWorkspaceShell = lazy(() => import('@/pages/ProjectWorkspaceShell'));
const ProjectCognitionShell = lazy(() => import('@/pages/ProjectCognitionShell'));
const CognitionOverviewPage = lazy(() => import('@/pages/CognitionOverviewPage'));
const CognitionStructurePage = lazy(() => import('@/pages/CognitionStructurePage'));
const CognitionKnowledgePage = lazy(() => import('@/pages/CognitionKnowledgePage'));
const CognitionHistoryPage = lazy(() => import('@/pages/CognitionHistoryPage'));
const NodeDetailPage = lazy(() => import('@/pages/NodeDetailPage'));
const ProjectOverviewPage = lazy(() => import('@/pages/ProjectOverviewPage'));
const ProjectModuleDetailPage = lazy(() => import('@/pages/ProjectModuleDetailPage'));
const ProjectSourcesPage = lazy(() => import('@/pages/ProjectSourcesPage'));
const ProjectSettingsPage = lazy(() => import('@/pages/ProjectSettingsPage'));
const ProjectOnboardingPage = lazy(() => import('@/pages/ProjectOnboardingPage'));

export function SettingsIndexRedirect() {
  const [params] = useSearchParams();
  const location = useLocation();
  const tab = params.get('tab');
  const allowed = ['general', 'llm', 'integrations', 'ops', 'audit'];
  const target = tab && allowed.includes(tab) ? tab : 'general';
  const next = new URLSearchParams(location.search);
  next.delete('tab');
  const search = next.toString() ? `?${next.toString()}` : '';
  return <Navigate to={withSearchAndHash(`/settings/${target}`, search, location.hash)} replace />;
}

export function ProjectSettingsIndexRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const [params] = useSearchParams();
  const location = useLocation();
  const tab = params.get('tab');
  const allowed = ['general', 'danger'];
  const target = tab && allowed.includes(tab) ? tab : 'general';
  const next = new URLSearchParams(location.search);
  next.delete('tab');
  const search = next.toString() ? `?${next.toString()}` : '';
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/settings/${target}`, search, location.hash)} replace />;
}

function GlobalAnalysisList() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><SessionListPage /></AnalysisScopeProvider>;
}
function GlobalAnalysisCreate() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><AnalysisCreatePage /></AnalysisScopeProvider>;
}
function GlobalSessionDetail() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><SessionDetailPage /></AnalysisScopeProvider>;
}
function GlobalReport() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><ReportPage /></AnalysisScopeProvider>;
}
function GlobalEvents() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><SessionEventsPage /></AnalysisScopeProvider>;
}
function GlobalCheckpoints() {
  return <AnalysisScopeProvider scope={globalAnalysisScope()}><CheckpointsPage /></AnalysisScopeProvider>;
}

function projectScopeOf(projectId: string) {
  return projectAnalysisScope(projectId);
}
function ProjectAnalysisList() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><SessionListPage /></AnalysisScopeProvider>;
}
function ProjectAnalysisCreate() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><AnalysisCreatePage /></AnalysisScopeProvider>;
}
function ProjectSessionDetail() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><SessionDetailPage /></AnalysisScopeProvider>;
}
function ProjectReport() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><ReportPage /></AnalysisScopeProvider>;
}
function ProjectEvents() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><SessionEventsPage /></AnalysisScopeProvider>;
}
function ProjectCheckpoints() {
  const { projectId = '' } = useParams<{ projectId: string }>();
  return <AnalysisScopeProvider scope={projectScopeOf(projectId)}><CheckpointsPage /></AnalysisScopeProvider>;
}

const PageSpinner = () => (
  <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '100vh' }}>
    <Spin size="large" />
  </div>
);

export default function App() {
  return (
    <AuthProvider>
      <ErrorBoundary>
        <Suspense fallback={<PageSpinner />}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/*"
              element={
                <AuthGuard>
                  <AppLayout>
                    <Routes>
                      <Route path="/" element={<Navigate to="/dashboard" replace />} />
                      <Route path="/dashboard" element={<DashboardPage />} />
                      <Route path="/search" element={<SearchResultsPage />} />
                      <Route path="/analysis" element={<GlobalAnalysisList />} />
                      <Route path="/analysis/new" element={<GlobalAnalysisCreate />} />
                      <Route path="/sessions/:sessionId" element={<GlobalReport />} />
                      <Route path="/sessions/:sessionId/report" element={<GlobalReport />} />
                      <Route path="/sessions/:sessionId/process" element={<GlobalSessionDetail />} />
                      <Route path="/sessions/:sessionId/events" element={<GlobalEvents />} />
                      <Route path="/sessions/:sessionId/checkpoints" element={<GlobalCheckpoints />} />
                      <Route path="/requirements" element={<RequirementsPage />} />
                      <Route path="/requirements/:projectId/:documentId" element={<RequirementsPage />} />

                      <Route path="/projects" element={<ProjectsPage />} />
                      <Route path="/projects/new" element={<ProjectOnboardingPage />} />
                      <Route
                        path="/projects/:projectId"
                        element={
                          <ProjectGuard>
                            <ProjectWorkspaceShell />
                          </ProjectGuard>
                        }
                      >
                        <Route index element={<ProjectOverviewPage />} />
                        <Route path="cognition" element={<ProjectCognitionShell />}>
                          <Route index element={<CognitionOverviewPage />} />
                          <Route path="structure" element={<CognitionStructurePage />} />
                          <Route path="structure/modules/:nodeId" element={<ProjectModuleDetailPage />} />
                          <Route path="nodes/:nodeId" element={<NodeDetailPage />} />
                          <Route path="knowledge" element={<CognitionKnowledgePage />} />
                          <Route path="history" element={<CognitionHistoryPage />} />
                        </Route>
                        <Route path="analysis" element={<ProjectAnalysisList />} />
                        <Route path="analysis/new" element={<ProjectAnalysisCreate />} />
                        <Route path="analysis/:sessionId" element={<ProjectReport />} />
                        <Route path="analysis/:sessionId/report" element={<ProjectReport />} />
                        <Route path="analysis/:sessionId/process" element={<ProjectSessionDetail />} />
                        <Route path="analysis/:sessionId/events" element={<ProjectEvents />} />
                        <Route path="analysis/:sessionId/checkpoints" element={<ProjectCheckpoints />} />
                        <Route path="sources" element={<ProjectSourcesPage />} />
                        <Route path="evaluation" element={<EvaluationCenterPage />} />
                        <Route path="settings" element={<ProjectSettingsIndexRedirect />} />
                        <Route path="settings/:section" element={<ProjectSettingsPage />} />
                      </Route>

                      <Route path="/settings" element={<SettingsIndexRedirect />} />
                      <Route path="/settings/:section" element={<SettingsPage />} />
                      <Route path="*" element={<Navigate to="/dashboard" replace />} />
                    </Routes>
                  </AppLayout>
                </AuthGuard>
              }
            />
          </Routes>
        </Suspense>
      </ErrorBoundary>
    </AuthProvider>
  );
}
