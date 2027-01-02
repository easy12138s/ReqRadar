import { lazy, Suspense } from 'react';
import { Routes, Route, Navigate, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { Spin } from 'antd';
import { AuthProvider } from '@/context/AuthContext';
import AuthGuard from '@/components/AuthGuard';
import ProjectGuard from '@/components/ProjectGuard';
import AppLayout from '@/components/AppLayout';
import ErrorBoundary from '@/components/ErrorBoundary';
import { withSearchAndHash } from '@/utils/routes';

const LoginPage = lazy(() => import('@/pages/LoginPage'));
const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const EvaluationCenterPage = lazy(() => import('@/pages/EvaluationCenterPage'));
const AnalysisCreatePage = lazy(() => import('@/pages/AnalysisCreatePage'));
const AnalysisSessionPage = lazy(() => import('@/pages/AnalysisSessionPage'));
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

export function LegacySessionRedirect() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const location = useLocation();
  const isExecution = location.pathname.endsWith('/events') || location.pathname.endsWith('/checkpoints') || location.pathname.endsWith('/process');
  const search = new URLSearchParams(location.search);
  search.set('view', isExecution ? 'execution' : 'artifact');
  if (location.pathname.endsWith('/checkpoints')) search.set('tab', 'checkpoints');
  return <Navigate to={withSearchAndHash(`/sessions/${sessionId}`, `?${search.toString()}`, location.hash)} replace />;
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
                      <Route path="/analysis" element={<SessionListPage />} />
                      <Route path="/analysis/new" element={<AnalysisCreatePage />} />
                      <Route path="/analysis/sessions/:sessionId" element={<AnalysisSessionPage />} />
                      <Route path="/sessions/:sessionId" element={<AnalysisSessionPage />} />
                      <Route path="/sessions/:sessionId/report" element={<LegacySessionRedirect />} />
                      <Route path="/sessions/:sessionId/process" element={<LegacySessionRedirect />} />
                      <Route path="/sessions/:sessionId/events" element={<LegacySessionRedirect />} />
                      <Route path="/sessions/:sessionId/checkpoints" element={<LegacySessionRedirect />} />
                      <Route path="/sessions" element={<Navigate to="/analysis" replace />} />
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
                        <Route path="sources" element={<ProjectSourcesPage />} />
                        <Route path="evaluation" element={<EvaluationCenterPage />} />
                        <Route path="settings" element={<ProjectSettingsIndexRedirect />} />
                        <Route path="settings/:section" element={<ProjectSettingsPage />} />
                      </Route>

                      <Route path="/settings" element={<Navigate to="/settings/general" replace />} />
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
