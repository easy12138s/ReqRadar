import { lazy, Suspense } from 'react';
import { Routes, Route, Navigate, useLocation, useParams } from 'react-router-dom';
import { Spin } from 'antd';
import { AuthProvider } from '@/context/AuthContext';
import AuthGuard from '@/components/AuthGuard';
import AppLayout from '@/components/AppLayout';
import ErrorBoundary from '@/components/ErrorBoundary';

const LoginPage = lazy(() => import('@/pages/LoginPage'));
const DashboardPage = lazy(() => import('@/pages/DashboardPage'));
const AnalysisCreatePage = lazy(() => import('@/pages/AnalysisCreatePage'));
const SessionDetailPage = lazy(() => import('@/pages/SessionDetailPage'));
const SessionEventsPage = lazy(() => import('@/pages/SessionEventsPage'));
const ReportPage = lazy(() => import('@/pages/ReportPage'));
const KnowledgeHubPage = lazy(() => import('@/pages/KnowledgeHubPage'));
const KnowledgeProjectShell = lazy(() => import('@/pages/KnowledgeProjectShell'));
const KnowledgeOverviewPage = lazy(() => import('@/pages/KnowledgeOverviewPage'));
const KnowledgeDashboard = lazy(() => import('@/pages/KnowledgeDashboard'));
const KnowledgeGraphPage = lazy(() => import('@/pages/KnowledgeGraphPage'));
const KnowledgePendingPage = lazy(() => import('@/pages/KnowledgePendingPage'));
const KnowledgeAuditPage = lazy(() => import('@/pages/KnowledgeAuditPage'));
const KnowledgeOpsPage = lazy(() => import('@/pages/KnowledgeOpsPage'));
const CheckpointsPage = lazy(() => import('@/pages/CheckpointsPage'));

// 新增页面（Phase 6 实现，当前为占位）
const ProjectsPage = lazy(() => import('@/pages/ProjectsPage'));
const ProjectProfilePage = lazy(() => import('@/pages/ProjectProfilePage'));
const KnowledgeManagePage = lazy(() => import('@/pages/KnowledgeManagePage'));
const ReleaseControlPage = lazy(() => import('@/pages/ReleaseControlPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const McpPage = lazy(() => import('@/pages/McpPage'));
const SessionListPage = lazy(() => import('@/pages/SessionListPage'));
const SearchResultsPage = lazy(() => import('@/pages/SearchResultsPage'));
const ProjectWorkspaceShell = lazy(() => import('@/pages/ProjectWorkspaceShell'));
const ProjectOverviewPage = lazy(() => import('@/pages/ProjectOverviewPage'));
const ProjectModulesPage = lazy(() => import('@/pages/ProjectModulesPage'));
const ProjectModuleDetailPage = lazy(() => import('@/pages/ProjectModuleDetailPage'));
const ProjectActivityPage = lazy(() => import('@/pages/ProjectActivityPage'));
const ProjectSourcesPage = lazy(() => import('@/pages/ProjectSourcesPage'));
const ProjectSettingsPage = lazy(() => import('@/pages/ProjectSettingsPage'));
const ProjectOnboardingPage = lazy(() => import('@/pages/ProjectOnboardingPage'));

export function LegacyKnowledgeRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  const prefix = `/knowledge/${projectId ?? ''}`;
  const rest = location.pathname.startsWith(prefix) ? location.pathname.slice(prefix.length) : '';
  return (
    <Navigate
      to={`/projects/${projectId}/knowledge${rest}${location.search}${location.hash}`}
      replace
    />
  );
}

export function LegacyProfileRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  return <Navigate to={`/projects/${projectId}/cognition/profile`} replace />;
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
                    <Route path="/sessions" element={<SessionListPage />} />
                    <Route path="/search" element={<SearchResultsPage />} />
                    <Route path="/analysis/new" element={<AnalysisCreatePage />} />
                    <Route path="/sessions/:sessionId" element={<SessionDetailPage />} />
                    <Route path="/sessions/:sessionId/events" element={<SessionEventsPage />} />
                    <Route path="/sessions/:sessionId/report" element={<ReportPage />} />
                    <Route path="/sessions/:sessionId/report/release" element={<ReleaseControlPage />} />
                    <Route path="/sessions/:sessionId/checkpoints" element={<CheckpointsPage />} />
                    <Route path="/knowledge" element={<KnowledgeHubPage />} />
                    <Route path="/knowledge/:projectId/*" element={<LegacyKnowledgeRedirect />} />
                    <Route path="/projects" element={<ProjectsPage />} />
                    <Route path="/projects/new" element={<ProjectOnboardingPage />} />
                    <Route path="/projects/:projectId" element={<ProjectWorkspaceShell />}>
                      <Route index element={<ProjectOverviewPage />} />
                      <Route path="cognition/profile" element={<ProjectProfilePage />} />
                      <Route path="cognition/domain" element={<ProjectProfilePage />} />
                      <Route path="cognition/architecture" element={<ProjectProfilePage />} />
                      <Route path="cognition/data" element={<ProjectProfilePage />} />
                      <Route path="cognition/governance" element={<ProjectProfilePage />} />
                      <Route path="cognition/runtime" element={<ProjectProfilePage />} />
                      <Route path="cognition/modules" element={<ProjectModulesPage />} />
                      <Route path="cognition/modules/:nodeId" element={<ProjectModuleDetailPage />} />
                      <Route path="knowledge" element={<KnowledgeProjectShell />}>
                        <Route index element={<KnowledgeOverviewPage />} />
                        <Route path="entries" element={<KnowledgeDashboard />} />
                        <Route path="graph" element={<KnowledgeGraphPage />} />
                        <Route path="pending" element={<KnowledgePendingPage />} />
                        <Route path="audit" element={<KnowledgeAuditPage />} />
                        <Route path="ops" element={<KnowledgeOpsPage />} />
                        <Route path="manage" element={<KnowledgeManagePage />} />
                      </Route>
                      <Route path="analysis" element={<SessionListPage />} />
                      <Route path="activity" element={<ProjectActivityPage />} />
                      <Route path="sources" element={<ProjectSourcesPage />} />
                      <Route path="settings" element={<ProjectSettingsPage />} />
                    </Route>
                    <Route
                      path="/projects/:projectId/profile"
                      element={<LegacyProfileRedirect />}
                    />
                    <Route path="/settings" element={<SettingsPage />} />
                    <Route path="/settings/mcp" element={<McpPage />} />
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
