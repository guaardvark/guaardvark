
import React, { Suspense } from "react";
import { BrowserRouter as Router, Routes, Route, Navigate, useLocation } from "react-router-dom";
import useNavigationCancel from "./hooks/useNavigationCancel";
import useGpuIntent from "./hooks/useGpuIntent";
import useKeyboardForwarding from "./hooks/useKeyboardForwarding";
import useAgentScreenPopoutSync from "./hooks/useAgentScreenPopoutSync";
import { AGENT_SCREEN_PATH } from "./utils/agentScreenChannel";
import useFileDropGuard from "./hooks/useFileDropGuard";
import {
  ThemeProvider as MuiThemeProvider,
  CssBaseline,
  Box,
  CircularProgress,
} from "@mui/material";
import { themes } from "./theme";
import { spacing } from "./theme/tokens";
import { themeCssVars } from "./theme/cssVars";
import { useLocalizedTheme } from "./i18n/muiLocale";
import { useAppStore } from "./stores/useAppStore";
import { BrandLogo } from "./components/branding";
import brand from "./config/brand";
import { landingRouteFor } from "./config/profile";
import { NAV_CHROME, navChromeWidth, pathIsActive } from "./config/navCatalog";
import { extensionRoutes, extensionHeaders, extensionLandingRoute } from "./extensions";
import lazyWithReload from "./utils/lazyWithReload";
import { useUiTranslation } from "./i18n";

import TrainingFloater from "./components/agent/TrainingFloater";
import FirstRunProfileDialog from "./components/modals/FirstRunProfileDialog";

import NotFoundPage from "./pages/NotFoundPage";

// The dashboard and the chat were part of the first download on every page.
// They load on demand like the rest; the page this tab opened on starts
// loading together with the app rather than after its first render, and the
// chat (the page most visits end up on) follows once the browser is idle.
const loadDashboardPage = () => import("./pages/DashboardPage");
const loadChatPage = () => import("./pages/ChatPage");
const DashboardPage = lazyWithReload(loadDashboardPage);
const ChatPage = lazyWithReload(loadChatPage);
if (typeof window !== "undefined") {
  const openedOn = window.location.pathname;
  const early = openedOn === "/" || openedOn.startsWith("/dashboard")
    ? loadDashboardPage
    : openedOn.startsWith("/chat") ? loadChatPage : null;
  // A failed early load is retried, and reported, by the route itself.
  early?.().catch(() => {});
}

// Lazy-loaded — loaded on demand when route is visited
const SettingsPage = lazyWithReload(() => import("./pages/SettingsPage"));
const AgentScreenPage = lazyWithReload(() => import("./pages/AgentScreenPage"));
const ProjectsPage = lazyWithReload(() => import("./pages/ProjectsPage"));
const TaskPage = lazyWithReload(() => import("./pages/TaskPage"));
const ActivityPage = lazyWithReload(() => import("./pages/ActivityPage"));
const DocumentsPage = lazyWithReload(() => import("./pages/DocumentsPage"));
const RulesPage = lazyWithReload(() => import("./pages/RulesPage"));
const ToolsPage = lazyWithReload(() => import("./pages/ToolsPage"));
const AgentsPage = lazyWithReload(() => import("./pages/AgentsPage"));
const AgentMemoryPage = lazyWithReload(() => import("./pages/AgentMemoryPage"));
const MCPServersPage = lazyWithReload(() => import("./pages/MCPServersPage"));
const WebsitesPage = lazyWithReload(() => import("./pages/WebsitesPage"));
const WebsiteDetailPage = lazyWithReload(() => import("./pages/WebsiteDetailPage"));
const FileGenerationPage = lazyWithReload(() => import("./pages/FileGenerationPage"));
const ProjectDetailPage = lazyWithReload(() => import("./pages/ProjectDetailPage"));
const ClientPage = lazyWithReload(() => import("./pages/ClientPage"));
const UploadPage = lazyWithReload(() => import("./pages/UploadPage"));
const TrainingPage = lazyWithReload(() => import("./pages/TrainingPage"));
const ImagesPage = lazyWithReload(() => import("./pages/ImagesPage"));
const VarkVidPage = lazyWithReload(() => import("./pages/VarkVidPage"));
const AudioFoundryPage = lazyWithReload(() => import("./pages/AudioFoundryPage"));
const VideoTextOverlayPage = lazyWithReload(() => import("./pages/VideoTextOverlayPage"));
const VideoToGifPage = lazyWithReload(() => import("./pages/VideoToGifPage"));
const VideoEditorPage = lazyWithReload(() => import("./pages/VideoEditorPage"));
const BulkImportDocumentsPage = lazyWithReload(() => import("./pages/BulkImportDocumentsPage"));
const CodeEditorPage = lazyWithReload(() => import("./pages/CodeEditorPage"));
const ContentLibraryPage = lazyWithReload(() => import("./pages/ContentLibraryPage"));
const ProgressTestPage = lazyWithReload(() => import("./pages/ProgressTestPage"));
const WordPressSitesPage = lazyWithReload(() => import("./pages/WordPressSitesPage"));
const WordPressPagesPage = lazyWithReload(() => import("./pages/WordPressPagesPage"));
const StickyNotesPage = lazyWithReload(() => import("./pages/StickyNotesPage"));
const DevToolsPage = lazyWithReload(() => import("./pages/DevToolsPage"));
const PluginsPage = lazyWithReload(() => import("./pages/PluginsPage"));
const RemoteAccessPage = lazyWithReload(() => import("./pages/RemoteAccessPage"));
const ConnectionsPage = lazyWithReload(() => import("./pages/ConnectionsPage"));
const SwarmPage = lazyWithReload(() => import("./pages/SwarmPage"));
const AutoresearchPage = lazyWithReload(() => import("./pages/AutoresearchPage"));
const OutreachPage = lazyWithReload(() => import("./pages/OutreachPage"));
const SystemMapPage = lazyWithReload(() => import("./pages/SystemMapPage"));
const SelfImprovementPage = lazyWithReload(() => import("./pages/SelfImprovementPage"));
const FilmCrewPage = lazyWithReload(() => import("./pages/FilmCrewPage"));
const MusicVideoPage = lazyWithReload(() => import("./pages/MusicVideoPage"));
const LongTakePage = lazyWithReload(() => import("./pages/LongTakePage"));
const CastStudioPage = lazyWithReload(() => import("./pages/CastStudioPage"));
const CastMemberPage = lazyWithReload(() => import("./pages/CastMemberPage"));
import Sidebar from "./components/layout/Sidebar";
import SoftwareNav from "./components/layout/SoftwareNav";
import ProgressFooterBar from "./components/layout/ProgressFooterBar";
import ModelDownloadTracker from "./components/layout/ModelDownloadTracker";
import { StatusProvider } from "./contexts/StatusContext";
import { HealthProvider } from "./contexts/HealthContext";
import BackendOfflineBanner from "./components/common/BackendOfflineBanner";
import UpdateAppliedBanner from "./components/common/UpdateAppliedBanner";
import ApiKeyRefusalNotice from "./components/common/ApiKeyRefusalNotice";
import NetworkAccessNotice from "./components/common/NetworkAccessNotice";
import UpdateNotice from "./components/common/UpdateNotice";
import { SnackbarProvider } from "./components/common/SnackbarProvider";
import { ErrorProvider } from "./components/common/ErrorProvider";
import ErrorBoundary, { ErrorResetContext } from "./components/common/ErrorBoundary";
import { LayoutProvider } from "./contexts/LayoutContext";
import { UnifiedProgressProvider } from './contexts/UnifiedProgressContext';
import { VoiceProvider } from "./contexts/VoiceContext";
import { VoiceSessionProvider } from "./contexts/VoiceSessionContext";
import { CameraSessionProvider } from "./contexts/CameraSessionContext";
import FloatingChatProvider from "./components/chat/FloatingChatProvider";
import KeyboardShortcutsOverlay from "./components/common/KeyboardShortcutsOverlay";
import DidYouKnowTip from "./components/common/DidYouKnowTip";
import GlobalSearchDialog from "./components/search/GlobalSearchDialog";
import { useGlobalSearchStore } from "./components/search/searchSources";
import useUncleNotifications from "./hooks/useUncleNotifications";

// Old links to the Approvals page (?tab=code, ?tab=chat_tools, ?tab=outreach) land where that card went.
function ApprovalsRedirect() {
  const tab = new URLSearchParams(useLocation().search).get("tab");
  const to = { code: "/self-improvement", chat_tools: "/tools" }[tab] || "/outreach";
  return <Navigate to={to} replace />;
}

function RedirectKeepingQuery({ to }) {
  return <Navigate to={`${to}${useLocation().search}`} replace />;
}

function UncleNotificationListener() {
  useUncleNotifications();
  return null;
}

const PageLoading = () => {
  const { t } = useUiTranslation();
  return (
    <Box sx={{ flexGrow: 1, display: "flex", justifyContent: "center", alignItems: "center" }}>
      <CircularProgress size={28} aria-label={t("common.loading")} />
    </Box>
  );
};

const AppLayout = ({ children }) => {
  // Cancel pending API requests on navigation — prevents DB pool exhaustion
  useNavigationCancel();
  // Signal GPU orchestrator on page navigation for predictive model loading
  useGpuIntent();
  const { pathname } = useLocation();

  const sidebarExpanded = useAppStore((state) => state.sidebarExpanded);
  const navChrome = useAppStore((state) => state.navChrome) || NAV_CHROME.SOFTWARE;
  const isSoftware = navChrome === NAV_CHROME.SOFTWARE;
  const drawerWidth = navChromeWidth(navChrome, sidebarExpanded);
  // Layout slot: an extension may add a header bar above every page.
  const headers = extensionHeaders();

  return (
    <Box
      sx={{
        display: "flex",
        flexDirection: isSoftware ? "column" : "row",
        height: "100vh",
        overflow: "hidden",
      }}
    >
      {isSoftware ? <SoftwareNav /> : navChrome !== NAV_CHROME.NONE && <Sidebar />}
      <Box
        component="main"
        data-main-content
        sx={(theme) => ({
          flexGrow: 1,
          display: "flex",
          flexDirection: "column",
          width: isSoftware ? "100%" : `calc(100% - ${drawerWidth}px)`,
          height: isSoftware ? undefined : "100vh",
          minHeight: 0,
          minWidth: 0,
          overflow: "hidden",
          position: "relative",
          transition: theme.transitions.create("width", {
            duration: 200,
            easing: theme.transitions.easing.easeInOut,
          }),
        })}
      >
        <Box
          sx={{
            flexGrow: 1,
            overflow: "hidden",
            display: "flex",
            flexDirection: "column",
            pb: `${spacing.footerHeight}px`,
          }}
        >
          {headers.map((Header, i) => (
            <Header key={i} />
          ))}
          {/* A page that crashes keeps the shell around it. Every boundary
              below clears on a route change without remounting the page. */}
          <ErrorResetContext.Provider value={pathname}>
            {/* A page whose code is still loading waits here, inside the
                shell, so the navigation and footer stay on screen. */}
            <ErrorBoundary>
              <Suspense fallback={<PageLoading />}>{children}</Suspense>
            </ErrorBoundary>
          </ErrorResetContext.Provider>
        </Box>
        <ProgressFooterBar />
      </Box>
    </Box>
  );
};

const GlobalTrainer = () => {
  const trainerOpen = useAppStore((state) => state.trainerOpen);
  const setTrainerOpen = useAppStore((state) => state.setTrainerOpen);
  return <TrainingFloater open={trainerOpen} onClose={() => setTrainerOpen(false)} />;
};

// Pages that bind Ctrl/Cmd+K themselves keep it: System Map focuses its own
// search and the Code Editor opens its command palette. A Monaco editor binds
// Ctrl+K too (components/code/CodeEditor.jsx) and keeps it wherever it sits.
const OWN_CTRL_K_ROUTES = ["/system-map", "/code-editor"];
const OWN_CTRL_K_SELECTOR = ".monaco-editor";

// Global search, opened by the menus' search icon or Ctrl/Cmd+K.
const GlobalSearch = () => {
  const { pathname } = useLocation();
  const openSearch = useGlobalSearchStore((state) => state.openSearch);
  React.useEffect(() => {
    const onKeyDown = (event) => {
      if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
      if (String(event.key).toLowerCase() !== "k") return;
      if (OWN_CTRL_K_ROUTES.some((route) => pathIsActive(route, pathname))) return;
      if (event.target?.closest?.(OWN_CTRL_K_SELECTOR)) return;
      event.preventDefault();
      openSearch();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [pathname, openSearch]);
  return <GlobalSearchDialog />;
};

// The floating chat, trainer, shortcut overlay, tips and search, on every page except
// the Agent Screen window: that window is the display alone, and anything
// floating over it would sit on top of what the person is clicking.
const AppOverlays = () => {
  const { pathname } = useLocation();
  if (pathname === AGENT_SCREEN_PATH) return null;
  return (
    <>
      <FloatingChatProvider />
      <GlobalTrainer />
      <KeyboardShortcutsOverlay />
      <DidYouKnowTip />
      <GlobalSearch />
    </>
  );
};

const AppContainer = () => {
  const themeName = useAppStore((state) => state.themeName);
  const theme = useLocalizedTheme(
    themes[themeName]?.theme ||
      themes[brand.defaultThemeKey]?.theme ||
      themes["guaardvark"].theme,
  );
  // A profile may land somewhere other than the dashboard (creator: /images).
  // The dashboard stays reachable at /dashboard — unlisted, not removed.
  const profile = useAppStore((state) => state.profile);
  const landingRoute = landingRouteFor(profile) || extensionLandingRoute();
  const fetchSystemInfo = useAppStore((state) => state.fetchSystemInfo);
  const systemName = useAppStore((state) => state.systemName);

  // Route keystrokes to DISPLAY=:99 when the user flips the toggle on either
  // floater. No-op when disabled.
  useKeyboardForwarding();
  // Only one of the floating viewer and the /agent-screen window shows.
  useAgentScreenPopoutSync();
  useFileDropGuard();

  // Fetch the chat page's code while nothing else is happening.
  React.useEffect(() => {
    const prefetch = () => loadChatPage().catch(() => {});
    if (typeof window.requestIdleCallback === "function") {
      const id = window.requestIdleCallback(prefetch, { timeout: 5000 });
      return () => window.cancelIdleCallback?.(id);
    }
    const id = setTimeout(prefetch, 2000);
    return () => clearTimeout(id);
  }, []);

  React.useEffect(() => {
    fetchSystemInfo();

    const initModelCache = async () => {
      try {
        const { initializeModelCache } = await import('./utils/modelUtils');
        await initializeModelCache();
      } catch (error) {
        console.warn('Failed to initialize model cache:', error);
      }
    };
    initModelCache();
  }, [fetchSystemInfo]);

  React.useEffect(() => {
    if (systemName) {
      document.title = systemName;
    } else {
      document.title = brand.appName;
    }
  }, [systemName]);

  // index.css declares these as static values, so body and scrollbars kept the
  // old dark defaults no matter which theme was chosen. Publish the active
  // palette to them, and to the browser chrome colour.
  React.useEffect(() => {
    const { palette } = theme;
    const root = document.documentElement;
    Object.entries(themeCssVars(palette)).forEach(([name, value]) => {
      if (value) root.style.setProperty(name, value);
    });
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", palette.background.default);
  }, [theme]);

  return (
    <MuiThemeProvider theme={theme}>
      <CssBaseline />
      <HealthProvider>
      <BackendOfflineBanner />
      <StatusProvider>
        <Router
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        >
          {/* Inside the Router: the restart modal's API-key advice links to Settings. */}
          <UpdateAppliedBanner />
          <UnifiedProgressProvider>
            <LayoutProvider>
              <VoiceProvider>
              <VoiceSessionProvider>
              <CameraSessionProvider>
                <SnackbarProvider>
                  <UncleNotificationListener />
                  <ModelDownloadTracker />
                  <ApiKeyRefusalNotice />
                  <NetworkAccessNotice />
                  <UpdateNotice />
                  <ErrorProvider>
                    <FirstRunProfileDialog />
                    <Suspense fallback={<Box sx={{ display: "flex", flexDirection: "column", justifyContent: "center", alignItems: "center", height: "100vh", gap: 2 }}><BrandLogo size={64} animate /><CircularProgress size={24} /></Box>}>
                    <Routes>
                      <Route
                        path="/"
                        element={
                          landingRoute ? (
                            <Navigate to={landingRoute} replace />
                          ) : (
                            <AppLayout>
                              <ErrorBoundary>
                                <DashboardPage />
                              </ErrorBoundary>
                            </AppLayout>
                          )
                        }
                      />
                      {/* The Agent Screen in its own window: no sidebar or header. */}
                      <Route
                        path="/agent-screen"
                        element={
                          <ErrorBoundary>
                            <AgentScreenPage />
                          </ErrorBoundary>
                        }
                      />
                      <Route
                        path="/dashboard"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <DashboardPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/notes"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <StickyNotesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/chat"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ChatPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/chat/:projectId"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ChatPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/documents"
                        element={
                          <AppLayout>
                            <DocumentsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/documents/bulk-import"
                        element={
                          <AppLayout>
                            <BulkImportDocumentsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/tasks"
                        element={
                          <AppLayout>
                            <TaskPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/activity"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ActivityPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/projects"
                        element={
                          <AppLayout>
                            <ProjectsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/projects/:projectId"
                        element={
                          <AppLayout>
                            <ProjectDetailPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/clients"
                        element={
                          <AppLayout>
                            <ClientPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/websites"
                        element={
                          <AppLayout>
                            <WebsitesPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/websites/:websiteId"
                        element={
                          <AppLayout>
                            <WebsiteDetailPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/images"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/audio"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <AudioFoundryPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/video"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/infographic"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/upscaling"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/video-text-overlay"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <VideoTextOverlayPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/video-to-gif"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <VideoToGifPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/varkvid"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <VarkVidPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/video-editor"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <VideoEditorPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/batch-images"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/image-edit"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/image-to-3d"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ImagesPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/rules"
                        element={
                          <AppLayout>
                            <RulesPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/tools"
                        element={
                          <AppLayout>
                            <ToolsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/agents"
                        element={
                          <AppLayout>
                            <AgentsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/agents/memory"
                        element={
                          <AppLayout>
                            <AgentMemoryPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/agents/mcp"
                        element={
                          <AppLayout>
                            <MCPServersPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/training"
                        element={
                          <AppLayout>
                            <TrainingPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/file-generation"
                        element={
                          <AppLayout>
                            <FileGenerationPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/settings"
                        element={
                          <AppLayout>
                            <SettingsPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/voice-chat"
                        element={<Navigate to="/settings#settings-voice-status" replace />}
                      />
                      <Route
                        path="/progress-test"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ProgressTestPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/dev-tools"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <DevToolsPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/plugins"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <PluginsPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/remote-access"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <RemoteAccessPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/connections"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <ConnectionsPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      {/* WordPress sites and pages are tabs of the Websites page; old links keep their query. */}
                      <Route path="/wordpress/sites" element={<RedirectKeepingQuery to="/websites/wordpress" />} />
                      <Route path="/wordpress/pages" element={<RedirectKeepingQuery to="/websites/wordpress/pages" />} />
                      {/* Accounts and posts moved into the Outreach page; old links still land. */}
                      <Route path="/social/accounts" element={<Navigate to="/outreach?accounts=1" replace />} />
                      <Route path="/social/posts" element={<Navigate to="/outreach?view=history" replace />} />
                      {/* The Approvals page was split up: outreach and posts on Outreach, held code on Self-Improvement, chat tools on Agent Tools. */}
                      <Route path="/approvals" element={<ApprovalsRedirect />} />
                      <Route
                        path="/swarm"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <SwarmPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/autoresearch"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <AutoresearchPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/film-crew"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <FilmCrewPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/long-take"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <LongTakePage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/music-video"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <MusicVideoPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/cast"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <CastStudioPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/cast/:subjectId"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <CastMemberPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/code-editor"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <CodeEditorPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/code-editor/:projectId"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <CodeEditorPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/upload"
                        element={
                          <AppLayout>
                            <UploadPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/content-library"
                        element={
                          <AppLayout>
                            <ContentLibraryPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/websites/wordpress"
                        element={
                          <AppLayout>
                            <WordPressSitesPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/websites/wordpress/pages"
                        element={
                          <AppLayout>
                            <WordPressPagesPage />
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/outreach"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <OutreachPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/system-map"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <SystemMapPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      <Route
                        path="/self-improvement"
                        element={
                          <AppLayout>
                            <ErrorBoundary>
                              <SelfImprovementPage />
                            </ErrorBoundary>
                          </AppLayout>
                        }
                      />
                      {/* Extension routes (extensions/<id>/frontend/index.jsx), ahead of the catch-all. */}
                      {extensionRoutes().map((r) => (
                        <Route
                          key={r.path}
                          path={r.path}
                          element={
                            <AppLayout>
                              {r.errorBoundary ? <ErrorBoundary>{r.element}</ErrorBoundary> : r.element}
                            </AppLayout>
                          }
                        />
                      ))}
                      <Route
                        path="*"
                        element={
                          <AppLayout>
                            <NotFoundPage />
                          </AppLayout>
                        }
                      />
                    </Routes>
                    </Suspense>
                    <AppOverlays />
                  </ErrorProvider>
                </SnackbarProvider>
              </CameraSessionProvider>
              </VoiceSessionProvider>
              </VoiceProvider>
            </LayoutProvider>
          </UnifiedProgressProvider>
        </Router>
      </StatusProvider>
      </HealthProvider>
    </MuiThemeProvider>
  );
};

function App() {
  return (
    <ErrorBoundary fullPage>
      <AppContainer />
    </ErrorBoundary>
  );
}

export default App;
