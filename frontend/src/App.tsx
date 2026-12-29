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
const SessionDetailPage = lazy(() => import('@/pages/SessionDetailPage'));
const SessionEventsPage = lazy(() => import('@/pages/SessionEventsPage'));
const ReportPage = lazy(() => import('@/pages/ReportPage'));
const KnowledgeProjectShell = lazy(() => import('@/pages/KnowledgeProjectShell'));
const KnowledgeAssetsPage = lazy(() => import('@/pages/KnowledgeAssetsPage'));
const KnowledgeGraphPage = lazy(() => import('@/pages/KnowledgeGraphPage'));
const KnowledgePendingPage = lazy(() => import('@/pages/KnowledgePendingPage'));
const KnowledgeAuditPage = lazy(() => import('@/pages/KnowledgeAuditPage'));
const KnowledgeOpsPage = lazy(() => import('@/pages/KnowledgeOpsPage'));
const CheckpointsPage = lazy(() => import('@/pages/CheckpointsPage'));
const ProjectsPage = lazy(() => import('@/pages/ProjectsPage'));
const ProjectProfilePage = lazy(() => import('@/pages/ProjectProfilePage'));
const ReleaseControlPage = lazy(() => import('@/pages/ReleaseControlPage'));
const SettingsPage = lazy(() => import('@/pages/SettingsPage'));
const SessionListPage = lazy(() => import('@/pages/SessionListPage'));
const SearchResultsPage = lazy(() => import('@/pages/SearchResultsPage'));
const ProjectWorkspaceShell = lazy(() => import('@/pages/ProjectWorkspaceShell'));
const ProjectCognitionShell = lazy(() => import('@/pages/ProjectCognitionShell'));
const CognitionOverviewPage = lazy(() => import('@/pages/CognitionOverviewPage'));
const ProjectOverviewPage = lazy(() => import('@/pages/ProjectOverviewPage'));
const ProjectModulesPage = lazy(() => import('@/pages/ProjectModulesPage'));
const ProjectModuleDetailPage = lazy(() => import('@/pages/ProjectModuleDetailPage'));
const ProjectActivityPage = lazy(() => import('@/pages/ProjectActivityPage'));
const ProjectSourcesPage = lazy(() => import('@/pages/ProjectSourcesPage'));
const ProjectSettingsPage = lazy(() => import('@/pages/ProjectSettingsPage'));
const ProjectOnboardingPage = lazy(() => import('@/pages/ProjectOnboardingPage'));

/** /knowledge/:projectId/*：旧知识库深链兼容，保留 query/hash。 */
export function LegacyKnowledgeRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  const prefix = `/knowledge/${projectId ?? ''}`;
  const rest = location.pathname.startsWith(prefix) ? location.pathname.slice(prefix.length) : '';
  const base = `/projects/${projectId}`;

  if (rest === '/graph' || rest.startsWith('/graph/')) {
    return <Navigate to={withSearchAndHash(`${base}/cognition/graph`, location.search, location.hash)} replace />;
  }
  if (rest === '/entries' || rest === '/manage') {
    const params = new URLSearchParams();
    params.set('view', rest === '/entries' ? 'cards' : 'table');
    new URLSearchParams(location.search).forEach((value, key) => {
      if (key !== 'view') params.append(key, value);
    });
    return <Navigate to={withSearchAndHash(`${base}/knowledge/assets`, `?${params.toString()}`, location.hash)} replace />;
  }
  if (rest === '/ops') {
    return <Navigate to={withSearchAndHash(`${base}/knowledge/quality`, location.search, location.hash)} replace />;
  }
  if (!rest || rest === '/') {
    return <Navigate to={withSearchAndHash(`${base}/knowledge/assets`, location.search, location.hash)} replace />;
  }
  return <Navigate to={withSearchAndHash(`${base}/knowledge${rest}`, location.search, location.hash)} replace />;
}

export function LegacyProfileRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/cognition/blueprint`, location.search, location.hash)} replace />;
}

export function LegacyCognitionAliasRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  const segment = location.pathname.split('/').filter(Boolean).pop() ?? 'profile';
  const hashMap: Record<string, string> = {
    profile: '',
    domain: '#domain',
    architecture: '#architecture',
    data: '#data_integration',
    governance: '#governance',
    runtime: '#runtime_evolution',
  };
  const hash = hashMap[segment] || '';
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/cognition/blueprint`, location.search, location.hash || hash)} replace />;
}

function LegacyKnowledgeTabRedirect({ target, view }: { target: 'assets' | 'quality'; view?: 'cards' | 'table' }) {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  const params = new URLSearchParams(location.search);
  if (view) params.set('view', view);
  const search = params.toString() ? `?${params.toString()}` : '';
  const path = target === 'assets' ? `/projects/${projectId}/knowledge/assets` : `/projects/${projectId}/knowledge/quality`;
  return <Navigate to={withSearchAndHash(path, search, location.hash)} replace />;
}

function LegacyActivityRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/cognition/evolution`, location.search, location.hash)} replace />;
}

function LegacyKnowledgeGraphRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/cognition/graph`, location.search, location.hash)} replace />;
}

function KnowledgeIndexRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const location = useLocation();
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/knowledge/assets`, location.search, location.hash)} replace />;
}

function KnowledgeHubRedirect() {
  const location = useLocation();
  return <Navigate to={withSearchAndHash('/projects', location.search, location.hash)} replace />;
}

function RedirectWithQuery({ to }: { to: string }) {
  const location = useLocation();
  return <Navigate to={withSearchAndHash(to, location.search, location.hash)} replace />;
}

function SettingsIndexRedirect() {
  const [params] = useSearchParams();
  const location = useLocation();
  const tab = params.get('tab');
  const allowed = ['general', 'llm', 'integrations', 'audit'];
  const target = tab && allowed.includes(tab) ? tab : 'general';
  const next = new URLSearchParams(location.search);
  next.delete('tab');
  const search = next.toString() ? `?${next.toString()}` : '';
  return <Navigate to={withSearchAndHash(`/settings/${target}`, search, location.hash)} replace />;
}

function ProjectSettingsIndexRedirect() {
  const { projectId } = useParams<{ projectId: string }>();
  const [params] = useSearchParams();
  const location = useLocation();
  const tab = params.get('tab');
  const allowed = ['general', 'evaluation', 'danger'];
  const target = tab && allowed.includes(tab) ? tab : 'general';
  const next = new URLSearchParams(location.search);
  next.delete('tab');
  const search = next.toString() ? `?${next.toString()}` : '';
  return <Navigate to={withSearchAndHash(`/projects/${projectId}/settings/${target}`, search, location.hash)} replace />;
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

                      <Route path="/knowledge" element={<KnowledgeHubRedirect />} />
                      <Route path="/knowledge/:projectId/*" element={<LegacyKnowledgeRedirect />} />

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
                          <Route path="blueprint" element={<ProjectProfilePage />} />
                          <Route path="graph" element={<KnowledgeGraphPage />} />
                          <Route path="modules" element={<ProjectModulesPage />} />
                          <Route path="modules/:nodeId" element={<ProjectModuleDetailPage />} />
                          <Route path="evolution" element={<ProjectActivityPage />} />
                          <Route path="profile" element={<LegacyCognitionAliasRedirect />} />
                          <Route path="domain" element={<LegacyCognitionAliasRedirect />} />
                          <Route path="architecture" element={<LegacyCognitionAliasRedirect />} />
                          <Route path="data" element={<LegacyCognitionAliasRedirect />} />
                          <Route path="governance" element={<LegacyCognitionAliasRedirect />} />
                          <Route path="runtime" element={<LegacyCognitionAliasRedirect />} />
                        </Route>
                        <Route path="knowledge" element={<KnowledgeProjectShell />}>
                          <Route index element={<KnowledgeIndexRedirect />} />
                          <Route path="assets" element={<KnowledgeAssetsPage />} />
                          <Route path="entries" element={<LegacyKnowledgeTabRedirect target="assets" view="cards" />} />
                          <Route path="manage" element={<LegacyKnowledgeTabRedirect target="assets" view="table" />} />
                          <Route path="graph" element={<LegacyKnowledgeGraphRedirect />} />
                          <Route path="ops" element={<LegacyKnowledgeTabRedirect target="quality" />} />
                          <Route path="quality" element={<KnowledgeOpsPage />} />
                          <Route path="pending" element={<KnowledgePendingPage />} />
                          <Route path="audit" element={<KnowledgeAuditPage />} />
                        </Route>
                        <Route path="analysis" element={<SessionListPage />} />
                        <Route path="activity" element={<LegacyActivityRedirect />} />
                        <Route path="sources" element={<ProjectSourcesPage />} />
                        <Route path="evaluation" element={<EvaluationCenterPage />} />
                        <Route path="settings" element={<ProjectSettingsIndexRedirect />} />
                        <Route path="settings/:section" element={<ProjectSettingsPage />} />
                      </Route>
                      <Route path="/projects/:projectId/profile" element={<LegacyProfileRedirect />} />
                      <Route path="/projects/:projectId/activity" element={<LegacyActivityRedirect />} />

                      <Route path="/settings" element={<SettingsIndexRedirect />} />
                      <Route path="/settings/mcp" element={<RedirectWithQuery to="/settings/integrations" />} />
                      <Route path="/settings/integrations" element={<SettingsPage />} />
                      <Route path="/settings/:section" element={<SettingsPage />} />
                      <Route path="/integrations/mcp" element={<RedirectWithQuery to="/settings/integrations" />} />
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
