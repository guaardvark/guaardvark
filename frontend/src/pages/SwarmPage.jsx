// frontend/src/pages/SwarmPage.jsx
// Swarm Orchestrator dashboard — real-time agent monitoring, launch, and management

import React, { useState, useEffect, useCallback } from "react";
import {
  Box,
  Typography,
  Paper,
  Grid,
  Card,
  CardContent,
  CardActions,
  Button,
  Chip,
  IconButton,
  Tooltip,
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  TextField,
  CircularProgress,
  Alert,
  Stack,
  Collapse,
  LinearProgress,
  Divider,
  Switch,
  FormControlLabel,
  Select,
  MenuItem,
  InputLabel,
  FormControl,
  FormHelperText,
  Tabs,
  Tab,
} from "@mui/material";
import {
  PlayArrow as LaunchIcon,
  Stop as CancelIcon,
  Refresh as RefreshIcon,
  MergeType as MergeIcon,
  Flight as FlightIcon,
  Cloud as OnlineIcon,
  CloudOff as OfflineIcon,
  Terminal as LogsIcon,
  Description as TemplateIcon,
  Edit as EditIcon,
  ExpandMore as ExpandIcon,
  ExpandLess as CollapseIcon,
  Speed as SpeedIcon,
  AttachMoney as CostIcon,
  DataUsage as TokensIcon,
  Schedule as TimeIcon,
  AccountTree as BranchIcon,
  CheckCircle as DoneIcon,
  Error as FailedIcon,
  HourglassEmpty as PendingIcon,
  Sync as RunningIcon,
  RateReview as ReviewIcon,
  Close as CloseIcon,
  Add as AddIcon,
} from "@mui/icons-material";
import { useTheme } from "@mui/material/styles";

import { CardWorkspace } from "../components/board";
import ScheduleRequestButton from "../components/jobs/ScheduleRequestButton";
import { useUiTranslation, translate, Trans } from "../i18n";
import PageLayout from "../components/layout/PageLayout";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import { useSnackbar } from "../components/common/SnackbarProvider";
import EntityContextMenu from "../components/common/EntityContextMenu";
import useContextMenu from "../hooks/useContextMenu";
import copyText from "../utils/copyText";
import { startPluginsForRoute } from "../hooks/useGpuIntent";
import { getPlugin } from "../api/pluginsService";
import SwarmGraph from "../components/swarm/SwarmGraph";
import {
  getAllStatus,
  launchSwarm,
  cancelSwarm,
  mergeSwarm,
  cleanupSwarm,
  getTemplates,
  getTemplateContent,
  saveTemplate,
  draftPlan,
  getTaskLogs,
  getTaskDiff,
  getConnectivity,
  getHistory,
  swarmService,
} from "../api/swarmService";

// poll interval in ms — fallback if Socket.IO fails or for initial sync
const POLL_INTERVAL = 10000;

// status -> color/icon mapping; a function so the labels follow the language
const statusConfig = () => ({
  pending: { color: "default", icon: <PendingIcon fontSize="small" />, label: translate("swarm.taskStatus.pending") },
  blocked: { color: "default", icon: <PendingIcon fontSize="small" />, label: translate("swarm.taskStatus.blocked") },
  queued: { color: "info", icon: <PendingIcon fontSize="small" />, label: translate("swarm.taskStatus.queued") },
  running: { color: "primary", icon: <RunningIcon fontSize="small" />, label: translate("swarm.taskStatus.running") },
  done: { color: "success", icon: <DoneIcon fontSize="small" />, label: translate("swarm.taskStatus.done") },
  failed: { color: "error", icon: <FailedIcon fontSize="small" />, label: translate("swarm.taskStatus.failed") },
  needs_review: { color: "warning", icon: <ReviewIcon fontSize="small" />, label: translate("swarm.taskStatus.needsReview") },
  merged: { color: "success", icon: <MergeIcon fontSize="small" />, label: translate("swarm.taskStatus.merged") },
  cancelled: { color: "default", icon: <CloseIcon fontSize="small" />, label: translate("swarm.taskStatus.cancelled") },
  // The agent exited cleanly but committed and changed nothing.
  no_changes: { color: "warning", icon: <ReviewIcon fontSize="small" />, label: translate("swarm.taskStatus.noChanges") },
  // The agent ran past agent_timeout_minutes and was stopped.
  timed_out: { color: "error", icon: <FailedIcon fontSize="small" />, label: translate("swarm.taskStatus.timedOut") },
});


const SWARM_PLUGIN_ID = "swarm";
const SWARM_ROUTE = "/swarm";

// Task states whose logs and diff are worth opening.
const VIEWABLE_TASK_STATUSES = ["running", "done", "failed", "needs_review", "no_changes", "timed_out"];

// ─── Main Page ───────────────────────────────────────────────────────

const SwarmPage = () => {
  const { t } = useUiTranslation();
  const theme = useTheme();
  const { showMessage } = useSnackbar();
  const itemMenu = useContextMenu();

  // state
  const [serviceOnline, setServiceOnline] = useState(false);
  const [connectivity, setConnectivity] = useState(null);
  const [swarms, setSwarms] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  // The plugin behind the page while its service is offline: turned off on
  // the Plugins page (or never turned on), being started, or why a start failed.
  const [pluginOff, setPluginOff] = useState(false);
  const [starting, setStarting] = useState(false);
  const [startProblem, setStartProblem] = useState(null);
  // What was pressed while the plugin was turned off, held until the person
  // agrees to turn it on.
  const [heldPress, setHeldPress] = useState(null);

  // dialogs
  const [launchOpen, setLaunchOpen] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [taskViewOpen, setTaskViewOpen] = useState(false);
  // logsNote/diffNote ("loading", "none", "failed") pick the placeholder shown
  // instead of logs or a diff; its text is translated at render.
  const [taskViewData, setTaskViewData] = useState({ 
    taskId: "", 
    swarmId: "", 
    logs: "", 
    logsNote: null, 
    diff: "", 
    diffNote: null, 
    tab: 0 
  });
  const [isDiffLoading, setIsDiffLoading] = useState(false);
  const [expandedSwarm, setExpandedSwarm] = useState(null);

  // editor state
  const [editorFilename, setEditorFilename] = useState("new_plan.md");
  const [editorContent, setEditorContent] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [aiPrompt, setAiPrompt] = useState("");
  const [isAiGenerating, setIsAiGenerating] = useState(false);

  // launch form
  const [planPath, setPlanPath] = useState("");
  const [repoPath, setRepoPath] = useState("");
  const [flightMode, setFlightMode] = useState(false);
  const [maxAgents, setMaxAgents] = useState(5);
  const [autoMerge, setAutoMerge] = useState(false);
  // Null until chosen here: the launch then follows the plugin's config.
  const [integrationPick, setIntegrationPick] = useState(null);
  const [removeFailedPick, setRemoveFailedPick] = useState(null);
  const [dirtyTreeSeen, setDirtyTreeSeen] = useState(false);
  const [selectedTemplate, setSelectedTemplate] = useState("");
  const [launching, setLaunching] = useState(false);
  // The agent backend picked in the launch dialog; "" until the person picks.
  const [runOnPick, setRunOnPick] = useState("");

  // ─── Data Fetching ─────────────────────────────────────────────

  const fetchStatus = useCallback(async () => {
    try {
      const res = await getAllStatus();
      if (res.success !== false) {
        const data = res.data || res;
        setSwarms(data.swarms || []);
        // A stopped service still answers 200, with an empty list.
        const online = data.service_online !== false;
        setServiceOnline(online);
        setError(null);
        if (online) {
          setPluginOff(false);
          setStartProblem(null);
        } else {
          try {
            const plugin = await getPlugin(SWARM_PLUGIN_ID);
            setPluginOff((plugin?.data || plugin)?.status === "disabled");
          } catch {
            // The Start button below still names what went wrong when pressed.
          }
        }
      }
    } catch {
      setServiceOnline(false);
    }
  }, []);

  const fetchConnectivity = useCallback(async () => {
    try {
      const res = await getConnectivity();
      if (res.success !== false) {
        setConnectivity(res.data || res);
      }
    } catch {
      // service offline
    }
  }, []);

  const fetchTemplates = useCallback(async () => {
    try {
      const res = await getTemplates();
      if (res.success !== false) {
        const data = res.data || res;
        // A plan with {NAMES} left to fill in is launched by the feature that
        // fills them, not from this page.
        setTemplates((data.templates || []).filter((tmpl) => !(tmpl.placeholders || []).length));
      }
    } catch {
      // silent
    }
  }, []);

  const fetchHistory = useCallback(async () => {
    try {
      const res = await getHistory(10);
      if (res.success !== false) {
        const data = res.data || res;
        setHistory(data.swarms || []);
      }
    } catch {
      // silent
    }
  }, []);

  // initial load
  useEffect(() => {
    const init = async () => {
      setLoading(true);
      await Promise.all([fetchStatus(), fetchConnectivity(), fetchTemplates(), fetchHistory()]);
      setLoading(false);
    };
    init();

    // Socket.IO real-time updates
    swarmService.connect();
    swarmService.onEvent((event) => {
      console.log("Real-time swarm event:", event);
      // Refresh status when any event happens
      fetchStatus();
      
      // If it's a completion event, also refresh history
      if (event.event_type === "swarm_completed" || event.event_type === "swarm_cancelled") {
        fetchHistory();
      }
    });

    return () => {
      swarmService.disconnect();
    };
  }, [fetchStatus, fetchConnectivity, fetchTemplates, fetchHistory]);

  // polling as fallback/safety only
  useEffect(() => {
    const interval = setInterval(fetchStatus, POLL_INTERVAL);
    return () => clearInterval(interval);
  }, [fetchStatus]);

  // Every launch dialog starts with no hosted backend picked.
  useEffect(() => {
    if (!launchOpen) setRunOnPick("");
  }, [launchOpen]);

  // ─── Actions ───────────────────────────────────────────────────

  // Template dropdown + template card share this handler. Picking a template
  // updates the plan-path field so the user can see exactly what will be
  // launched; picking the empty "Custom plan file" option clears the
  // selection but leaves any manually typed path alone.
  const handleTemplateSelect = (filename) => {
    setSelectedTemplate(filename);
    if (filename) {
      const picked = templates.find((tmpl) => tmpl.filename === filename);
      setPlanPath(picked?.plan_path || `plugins/swarm/templates/${filename}`);
    }
  };

  const integration = integrationPick ?? connectivity?.integration ?? "merge";
  const removeFailed = removeFailedPick ?? connectivity?.remove_failed_branches ?? false;

  // Backends this launch could run on: installed, and local when Flight Mode
  // is on. A local one is what the service uses anyway, so it is preselected;
  // a hosted one runs only when the person picks it.
  const runOnOptions = (connectivity?.backends || [])
    .filter((b) => b.installed && (flightMode ? !b.requires_internet : b.available))
    // Backends that run on this machine first, then by the service's own order.
    .sort((a, b) => a.requires_internet - b.requires_internet || a.priority - b.priority);
  const runOn =
    runOnOptions.find((b) => b.name === runOnPick) ||
    runOnOptions.find((b) => !b.requires_internet) ||
    null;
  const backendLabel = (b) =>
    t(b.requires_internet ? "swarm.runOn.hosted" : "swarm.runOn.local", {
      name: t(`swarm.runOn.names.${b.name}`, { defaultValue: b.name }),
    });

  const handleLaunch = async () => {
    const path = planPath.trim();
    if (!path) {
      showMessage(t("swarm.messages.enterPlanPath"), "warning");
      return;
    }

    setLaunching(true);
    try {
      const res = await launchSwarm({
        planPath: path,
        repoPath: repoPath.trim(),
        flightMode,
        maxAgents,
        autoMerge,
        integration: integrationPick ?? undefined,
        removeFailedBranches: removeFailedPick ?? undefined,
        acknowledgeDirtyTree: dirtyTreeSeen,
        defaultBackend: runOn?.name,
      });
      if (res.success !== false) {
        const data = res.data || res;
        showMessage(t("swarm.messages.launched", { id: data.swarm_id }), "success");
        setLaunchOpen(false);
        setPlanPath("");
        setRepoPath("");
        setSelectedTemplate("");
        setDirtyTreeSeen(false);
        await fetchStatus();
      } else {
        showMessage(res.message || t("swarm.messages.launchFailed"), "error");
      }
    } catch (err) {
      // A checkout with uncommitted changes: agents start from the last
      // commit, so those changes are not in their copies. Say so in the
      // dialog; the next press of Launch goes ahead.
      if (!dirtyTreeSeen && /uncommitted changes/i.test(err.message || "")) {
        setDirtyTreeSeen(true);
      } else {
        showMessage(err.message || t("swarm.messages.launchFailed"), "error");
      }
    } finally {
      setLaunching(false);
    }
  };

  const handleCancel = async (swarmId) => {
    if (!swarmId) { showMessage(t("swarm.messages.noSwarmId"), "warning"); return; }
    try {
      const res = await cancelSwarm(swarmId);
      showMessage(res.message || t("swarm.messages.cancelled"), "success");
      await fetchStatus();
    } catch (err) {
      showMessage(err.message || t("swarm.messages.cancelFailed"), "error");
    }
  };

  const handleMerge = async (swarmId) => {
    if (!swarmId) { showMessage(t("swarm.messages.noSwarmId"), "warning"); return; }
    try {
      const res = await mergeSwarm(swarmId);
      const data = res.data || res;
      showMessage(
        t("swarm.messages.merged", { merged: data.merged || 0, conflicts: data.conflicts || 0 }),
        data.conflicts > 0 ? "warning" : "success"
      );
      await fetchStatus();
    } catch (err) {
      showMessage(err.message || t("swarm.messages.mergeFailed"), "error");
    }
  };

  const handleCleanup = async (swarmId) => {
    if (!swarmId) { showMessage(t("swarm.messages.noSwarmId"), "warning"); return; }
    try {
      // Branches whose work was never merged are kept by the service and
      // named in its reply.
      const res = await cleanupSwarm(swarmId, { deleteBranches: true });
      const kept = (res.data || res).branches_kept || [];
      showMessage(res.message || t("swarm.messages.cleanedUp"), kept.length ? "warning" : "success");
      await fetchStatus();
      await fetchHistory();
    } catch (err) {
      showMessage(err.message || t("swarm.messages.cleanupFailed"), "error");
    }
  };

  const handleViewTask = async (swarmId, taskId, initialTab = 0) => {
    setTaskViewData({ taskId, swarmId, logs: "", logsNote: "loading", diff: "", diffNote: null, tab: initialTab });
    setTaskViewOpen(true);
    
    try {
      // Always fetch logs first
      const logsRes = await getTaskLogs(swarmId, taskId);
      const logsData = logsRes.data || logsRes;
      
      setTaskViewData(prev => ({ 
        ...prev, 
        logs: logsData.logs || "", 
        logsNote: logsData.logs ? null : "none" 
      }));

      // If opening diff tab, fetch it immediately
      if (initialTab === 1) {
        fetchDiff(swarmId, taskId);
      }
    } catch (err) {
      showMessage(t("swarm.messages.logsFailed"), "error");
    }
  };

  const fetchDiff = async (swarmId, taskId) => {
    setIsDiffLoading(true);
    try {
      const res = await getTaskDiff(swarmId, taskId);
      const data = res.data || res;
      setTaskViewData(prev => ({ 
        ...prev, 
        diff: data.diff || "", 
        diffNote: data.diff ? null : "none" 
      }));
    } catch (err) {
      setTaskViewData(prev => ({ ...prev, diff: "", diffNote: "failed" }));
    } finally {
      setIsDiffLoading(false);
    }
  };

  // Start the plugin for a press that needs it, then carry on with the press.
  // The backend turns the plugin on first when it was off.
  const startSwarmPlugin = async (then) => {
    setHeldPress(null);
    setStarting(true);
    setStartProblem(null);
    let problem = null;
    try {
      const res = await startPluginsForRoute(SWARM_ROUTE);
      if (!res?.success) problem = res?.error || t("swarm.plugin.startFailedUnknown");
    } catch (err) {
      problem = err?.message || t("swarm.plugin.startFailedUnknown");
    }
    setStarting(false);
    if (problem) {
      setStartProblem(problem);
      fetchStatus();
      return;
    }
    setServiceOnline(true);
    setPluginOff(false);
    await Promise.all([fetchStatus(), fetchConnectivity(), fetchTemplates(), fetchHistory()]);
    then?.();
  };

  // Run a press that needs the swarm service. Stopped: started here. Turned
  // off: the person is told and asked, since turning it on is their choice.
  const whenServiceReady = (then) => {
    if (serviceOnline) return then();
    if (starting) return undefined;
    if (pluginOff) return setHeldPress(() => then);
    return startSwarmPlugin(then);
  };
  const openLaunch = () => whenServiceReady(() => (setDirtyTreeSeen(false), setLaunchOpen(true)));

  const handleOpenEditor = async (filename = "") => {
    if (filename) {
      try {
        const res = await getTemplateContent(filename);
        const data = res.data || res;
        setEditorFilename(filename);
        setEditorContent(data.content || "");
      } catch (err) {
        showMessage(t("swarm.messages.templateLoadFailed"), "error");
        return;
      }
    } else {
      setEditorFilename("new_plan.md");
      setEditorContent("# New Swarm Plan\n\n## Task 1\nAssign to: any\nFiles: []\nDeps: []\nDescription: Do something...");
    }
    setEditorOpen(true);
  };

  const handleSavePlan = async () => {
    if (!editorFilename.trim() || !editorContent.trim()) {
      showMessage(t("swarm.messages.filenameAndContentRequired"), "warning");
      return;
    }
    
    setIsSaving(true);
    try {
      const res = await saveTemplate(editorFilename, editorContent);
      if (res.success !== false) {
        showMessage(t("swarm.messages.planSaved"), "success");
        await fetchTemplates();
        const saved = res.data || res;
        setPlanPath(saved.plan_path || `data/outputs/swarm_plans/${saved.filename || editorFilename}`);
        setEditorOpen(false);
      } else {
        showMessage(res.message || t("swarm.messages.saveFailed"), "error");
      }
    } catch (err) {
      showMessage(err.message || t("swarm.messages.saveFailed"), "error");
    } finally {
      setIsSaving(false);
    }
  };

  // Right-click items for a swarm, a task, a past swarm or a template; each
  // mirrors the buttons and conditions shown on that item.
  const itemMenuActions = () => {
    const p = itemMenu.payload;
    if (!p) return [];
    if (p.kind === "swarm") {
      const { swarm } = p;
      const isRunning = swarm.status === "running";
      const isExpanded = expandedSwarm === swarm.swarm_id;
      const actions = [
        isRunning && { label: t("swarm.actions.cancel"), onClick: () => handleCancel(swarm.swarm_id), color: "error.main" },
        !isRunning && (swarm.tasks || []).length > 0 && { label: t("swarm.actions.mergeAll"), onClick: () => handleMerge(swarm.swarm_id) },
        !isRunning && { label: t("swarm.actions.cleanUp"), onClick: () => handleCleanup(swarm.swarm_id) },
      ].filter(Boolean);
      if (actions.length) actions[0] = { ...actions[0], dividerBefore: true };
      return [
        {
          label: isExpanded ? t("swarm.menu.collapse") : t("swarm.menu.expand"),
          onClick: () => setExpandedSwarm(isExpanded ? null : swarm.swarm_id),
        },
        ...actions,
        { label: t("swarm.menu.copySwarmId"), onClick: () => copyText(swarm.swarm_id), dividerBefore: true },
      ];
    }
    if (p.kind === "task") {
      const { swarmId, task } = p;
      const canView = VIEWABLE_TASK_STATUSES.includes(task.status);
      return [
        canView && { label: t("swarm.menu.viewLogs"), onClick: () => handleViewTask(swarmId, task.id) },
        canView && { label: t("swarm.menu.viewDiff"), onClick: () => handleViewTask(swarmId, task.id, 1) },
        task.branch_name && {
          label: t("swarm.menu.copyBranchName"),
          onClick: () => copyText(task.branch_name),
          dividerBefore: canView,
        },
        { label: t("swarm.menu.copyTaskId"), onClick: () => copyText(task.id), dividerBefore: canView && !task.branch_name },
      ];
    }
    if (p.kind === "history") {
      return [
        { label: t("swarm.actions.cleanUp"), onClick: () => handleCleanup(p.h.swarm_id) },
        { label: t("swarm.menu.copySwarmId"), onClick: () => copyText(p.h.swarm_id), dividerBefore: true },
      ];
    }
    if (p.kind === "template") {
      return [
        {
          label: t("swarm.menu.launch"),
          onClick: () => {
            handleTemplateSelect(p.tmpl.filename);
            openLaunch();
          },
        },
      ];
    }
    return [];
  };

  const handleAiPlanBuilder = async () => {
    if (!aiPrompt.trim()) {
      showMessage(t("swarm.messages.enterGoal"), "warning");
      return;
    }

    setIsAiGenerating(true);
    try {
      const res = await draftPlan(aiPrompt.trim());
      const drafted = res.data || res;
      if (drafted.markdown) {
        setEditorContent(drafted.markdown);
        showMessage(t("swarm.messages.planGenerated"), "success");
      } else {
        showMessage(res.message || t("swarm.messages.aiGenerationFailed"), "error");
      }
    } catch (err) {
      // The backend says why: no model loaded, or a reply that held no plan.
      showMessage(err.message || t("swarm.messages.aiGenerationFailed"), "error");
    } finally {
      setIsAiGenerating(false);
    }
  };

  // ─── Render ────────────────────────────────────────────────────

  const isOnline = connectivity?.online ?? false;

  return (
    <PageLayout
      title={t("swarm.title")}
      variant="standard"
      actions={
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <Chip
            icon={isOnline ? <OnlineIcon /> : <OfflineIcon />}
            label={isOnline ? t("swarm.header.online") : t("swarm.header.offline")}
            color={isOnline ? "success" : "default"}
            size="small"
            variant="outlined"
          />
          {!serviceOnline && (
            <Chip label={t("swarm.header.serviceOffline")} color="error" size="small" variant="outlined" />
          )}
          <Button
            variant="outlined"
            size="small"
            startIcon={<RefreshIcon />}
            onClick={() => {
              fetchStatus();
              fetchConnectivity();
              fetchHistory();
            }}
          >
            {t("swarm.header.refresh")}
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<AddIcon />}
            onClick={() => whenServiceReady(() => handleOpenEditor())}
          >
            {t("swarm.header.createPlan")}
          </Button>
        </Stack>
      }
    >
      <PagePrimaryAction>
        <Button
          variant="contained"
          startIcon={<LaunchIcon />}
          onClick={openLaunch}
        >
          {t("swarm.header.launchSwarm")}
        </Button>
      </PagePrimaryAction>
      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {!loading && !serviceOnline && (
        <Alert
          severity={starting ? "info" : startProblem ? "error" : "warning"}
          sx={{ mb: 2 }}
          action={
            <Button
              color="inherit"
              size="small"
              startIcon={starting ? <CircularProgress size={14} color="inherit" /> : <LaunchIcon />}
              disabled={starting}
              onClick={() => startSwarmPlugin()}
            >
              {pluginOff ? t("swarm.plugin.turnOnAndStart") : t("swarm.plugin.start")}
            </Button>
          }
        >
          {starting
            ? t("swarm.plugin.starting")
            : startProblem
              ? t("swarm.plugin.startFailed", { error: startProblem })
              : pluginOff
                ? t("swarm.plugin.turnedOff")
                : t("swarm.plugin.stopped")}
        </Alert>
      )}
      <Dialog open={Boolean(heldPress)} onClose={() => setHeldPress(null)}>
        <DialogTitle>{t("swarm.plugin.turnedOffTitle")}</DialogTitle>
        <DialogContent>
          <Typography variant="body2">{t("swarm.plugin.turnedOffAsk")}</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setHeldPress(null)}>{t("swarm.plugin.notNow")}</Button>
          <Button variant="contained" onClick={() => startSwarmPlugin(heldPress)}>
            {t("swarm.plugin.turnOnAndStart")}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Running swarms, templates and past swarms are cards on the shared board. */}
      <CardWorkspace
        boardKey="swarm"
        cards={[
          {
            id: "active",
            title: t("swarm.sections.activeSwarms"),
            layout: { x: 0, y: 0, w: 110, h: 90 },
            body: (
              <Box sx={{ p: 1.5 }}>
      {swarms.length > 0 ? (
        <Box>
          <Stack spacing={2}>
            {swarms.map((swarm) => (
              <SwarmCard
                key={swarm.swarm_id}
                swarm={swarm}
                expanded={expandedSwarm === swarm.swarm_id}
                onToggleExpand={() =>
                  setExpandedSwarm(
                    expandedSwarm === swarm.swarm_id ? null : swarm.swarm_id
                  )
                }
                onCancel={handleCancel}
                onMerge={handleMerge}
                onCleanup={handleCleanup}
                onViewTask={handleViewTask}
                onItemContextMenu={itemMenu.open}
                theme={theme}
                />            ))}
          </Stack>
        </Box>
      ) : !loading && (
        <Paper
          sx={{
            p: 6,
            textAlign: "center",
            border: "1px solid",
            borderColor: "divider",
          }}
        >
          <FlightIcon
            sx={{ fontSize: 64, color: "text.secondary", mb: 2 }}
          />
          <Typography variant="h6" sx={{ mb: 1 }}>
            {t("swarm.empty.title")}
          </Typography>
          <Typography variant="body2" sx={{ color: "text.secondary", mb: 3 }}>
            {t("swarm.empty.description")}
          </Typography>
          <Button
            variant="contained"
            startIcon={<LaunchIcon />}
            onClick={openLaunch}
          >
            {t("swarm.empty.launchFirst")}
          </Button>
        </Paper>
      )}
              </Box>
            ),
          },
          {
            id: "templates",
            title: t("swarm.sections.quickLaunchTemplates"),
            layout: { x: 110, y: 0, w: 65, h: 45 },
            body: (
              <Box sx={{ p: 1.5 }}>
      {templates.length > 0 ? (
        <Box>
          <Grid container spacing={2}>
            {templates.map((tmpl) => (
              <Grid key={tmpl.filename} size={{ xs: 12, sm: 6 }}>
                <Card
                  sx={{
                    cursor: "pointer",
                    border: "1px solid",
                    borderColor: "divider",
                    transition: "all 0.2s",
                    "&:hover": {
                      borderColor: "primary.main",
                      boxShadow: theme.shadows[2],
                    },
                  }}
                  onClick={() => {
                    handleTemplateSelect(tmpl.filename);
                    openLaunch();
                  }}
                  onContextMenu={(e) => itemMenu.open(e, { kind: "template", tmpl })}
                >
                  <CardContent>
                    <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 1 }}>
                      <TemplateIcon fontSize="small" color="primary" />
                      <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>
                        {tmpl.title}
                      </Typography>
                    </Stack>
                    <Typography variant="body2" sx={{ color: "text.secondary", mb: 1 }}>
                      {tmpl.description}
                    </Typography>
                    <Chip
                      label={t("swarm.taskCount", { count: tmpl.task_count })}
                      size="small"
                      variant="outlined"
                    />
                  </CardContent>
                </Card>
              </Grid>
            ))}
          </Grid>
        </Box>
      ) : (
        <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("swarm.sections.noTemplates")}</Typography>
      )}
              </Box>
            ),
          },
          {
            id: "history",
            title: t("swarm.sections.recentSwarms"),
            layout: { x: 110, y: 45, w: 65, h: 45 },
            body: (
              <Box sx={{ p: 1.5 }}>
      {history.length > 0 ? (
        <Box>
          <Stack spacing={1}>
            {history.map((h) => (
              <Paper
                key={h.swarm_id}
                onContextMenu={(e) => itemMenu.open(e, { kind: "history", h })}
                sx={{
                  p: 2,
                  border: "1px solid",
                  borderColor: "divider",
                }}
              >
                <Stack
                  direction="row"
                  sx={{ justifyContent: "space-between", alignItems: "center" }}
                >
                  <Box>
                    <Typography variant="body2" sx={{ fontWeight: 600 }}>
                      {h.swarm_id}
                    </Typography>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>
                      {t("swarm.taskCount", { count: h.task_count })}
                      {h.flight_mode ? ` | ${t("swarm.flightMode")}` : ""}
                      {usageParts(h.usage_reported, h.total_tokens, h.total_cost_usd)
                        .map((part) => ` | ${part}`)
                        .join("")}
                    </Typography>
                  </Box>
                  <IconButton
                    size="small"
                    onClick={() => handleCleanup(h.swarm_id)}
                  >
                    <Tooltip title={t("swarm.history.cleanUp")}>
                      <CloseIcon fontSize="small" />
                    </Tooltip>
                  </IconButton>
                </Stack>
              </Paper>
            ))}
          </Stack>
        </Box>
      ) : (
        <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("swarm.sections.noHistory")}</Typography>
      )}
              </Box>
            ),
          },
        ]}
      />

      {/* ─── Launch Dialog ──────────────────────────────────────── */}
      <Dialog
        open={launchOpen}
        onClose={() => setLaunchOpen(false)}
        maxWidth="sm"
        fullWidth
      >
        <DialogTitle>{t("swarm.launchDialog.title")}</DialogTitle>
        <DialogContent>
          <Stack spacing={2.5} sx={{ mt: 1 }}>
            {templates.length > 0 && (
              <FormControl fullWidth size="small">
                <InputLabel>{t("swarm.launchDialog.template")}</InputLabel>
                <Select
                  value={selectedTemplate}
                  label={t("swarm.launchDialog.template")}
                  onChange={(e) => handleTemplateSelect(e.target.value)}
                >
                  <MenuItem value="">
                    <em>{t("swarm.launchDialog.customPlanFile")}</em>
                  </MenuItem>
                  {templates.map((tmpl) => (
                    <MenuItem key={tmpl.filename} value={tmpl.filename}>
                      {t("swarm.launchDialog.templateOption", { title: tmpl.title, count: tmpl.task_count })}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
            )}

            <TextField
              label={t("swarm.launchDialog.planPath")}
              value={planPath}
              onChange={(e) => setPlanPath(e.target.value)}
              fullWidth
              size="small"
              placeholder={t("swarm.launchDialog.planPathPlaceholder")}
              helperText={t("swarm.launchDialog.planPathHelp")}
            />

            {runOnOptions.length > 0 ? (
              <FormControl fullWidth size="small" required>
                <InputLabel id="swarm-run-on-label">{t("swarm.runOn.label")}</InputLabel>
                <Select
                  labelId="swarm-run-on-label"
                  value={runOn?.name || ""}
                  label={t("swarm.runOn.label")}
                  onChange={(e) => setRunOnPick(e.target.value)}
                >
                  {runOnOptions.map((b) => (
                    <MenuItem key={b.name} value={b.name}>
                      {backendLabel(b)}
                    </MenuItem>
                  ))}
                </Select>
                {!runOn && <FormHelperText>{t("swarm.runOn.choose")}</FormHelperText>}
                {runOn?.requires_internet && (
                  <FormHelperText>
                    {t(`swarm.runOn.notes.${runOn.name}`, { defaultValue: t("swarm.runOn.hostedNote") })}
                  </FormHelperText>
                )}
              </FormControl>
            ) : connectivity && (
              <Alert severity="warning" variant="outlined">
                {flightMode ? t("swarm.runOn.noneOffline") : t("swarm.runOn.none")}
              </Alert>
            )}

            <TextField
              label={t("swarm.launchDialog.repoPath")}
              value={repoPath}
              onChange={(e) => setRepoPath(e.target.value)}
              fullWidth
              size="small"
              placeholder={t("swarm.launchDialog.repoPathPlaceholder")}
              helperText={t("swarm.launchDialog.repoPathHelp")}
            />

            <TextField
              label={t("swarm.launchDialog.maxAgents")}
              type="number"
              value={maxAgents}
              onChange={(e) =>
                setMaxAgents(Math.max(1, parseInt(e.target.value) || 1))
              }
              fullWidth
              size="small"
              slotProps={{
                htmlInput: { min: 1, max: 20 }
              }}
            />

            <Stack direction="row" spacing={2}>
              <FormControlLabel
                control={
                  <Switch
                    checked={flightMode}
                    onChange={(e) => setFlightMode(e.target.checked)}
                  />
                }
                label={
                  <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                    <FlightIcon fontSize="small" />
                    <span>{t("swarm.flightMode")}</span>
                  </Stack>
                }
              />
              <FormControlLabel
                control={
                  <Switch
                    checked={autoMerge}
                    onChange={(e) => setAutoMerge(e.target.checked)}
                  />
                }
                label={t("swarm.launchDialog.autoMerge")}
              />
            </Stack>

            <FormControl fullWidth size="small">
              <InputLabel id="swarm-integration-label">{t("swarm.launchDialog.integration")}</InputLabel>
              <Select
                labelId="swarm-integration-label"
                value={integration}
                label={t("swarm.launchDialog.integration")}
                onChange={(e) => setIntegrationPick(e.target.value)}
              >
                <MenuItem value="merge">{t("swarm.launchDialog.integrationMerge")}</MenuItem>
                <MenuItem value="cherry-pick">{t("swarm.launchDialog.integrationCherryPick")}</MenuItem>
              </Select>
              <FormHelperText>
                {integration === "cherry-pick"
                  ? t("swarm.launchDialog.integrationCherryPickHelp")
                  : t("swarm.launchDialog.integrationMergeHelp")}
              </FormHelperText>
            </FormControl>

            <Box>
              <FormControlLabel
                control={
                  <Switch
                    checked={removeFailed}
                    onChange={(e) => setRemoveFailedPick(e.target.checked)}
                  />
                }
                label={t("swarm.launchDialog.removeFailed")}
              />
              <FormHelperText>{t("swarm.launchDialog.removeFailedHelp")}</FormHelperText>
            </Box>

            {flightMode && runOnOptions.length > 0 && (
              <Alert severity="info" variant="outlined">
                {t("swarm.launchDialog.flightModeInfo")}
              </Alert>
            )}
            {dirtyTreeSeen && (
              <Alert severity="warning" variant="outlined">
                {t("swarm.launchDialog.dirtyTree")}
              </Alert>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setLaunchOpen(false)} disabled={launching}>
            {t("swarm.launchDialog.cancel")}
          </Button>
          <ScheduleRequestButton
            disabled={launching || !planPath.trim() || !runOn}
            onScheduled={() => setLaunchOpen(false)}
            job={() => ({
              type: "swarm",
              name: t("swarm.launchDialog.scheduledName", { plan: planPath.trim().split("/").pop() }),
              request: {
                plan_path: planPath.trim(),
                repo_path: repoPath.trim() || undefined,
                flight_mode: flightMode,
                max_agents: maxAgents,
                auto_merge: autoMerge,
                integration: integrationPick ?? undefined,
                remove_failed_branches: removeFailedPick ?? undefined,
                default_backend: runOn?.name,
                dry_run: false,
                self_code: false,
                acknowledge_dirty_tree: false,
              },
            })}
          />
          <Button
            onClick={handleLaunch}
            variant="contained"
            disabled={launching || !planPath.trim() || !runOn}
            startIcon={
              launching ? (
                <CircularProgress size={18} />
              ) : flightMode ? (
                <FlightIcon />
              ) : (
                <LaunchIcon />
              )
            }
          >
            {flightMode ? t("swarm.launchDialog.launchFlightMode") : t("swarm.launchDialog.launch")}
          </Button>
        </DialogActions>
      </Dialog>

      {/* ─── Plan Editor Dialog ──────────────────────────────────── */}
      <Dialog
        open={editorOpen}
        onClose={() => !isSaving && setEditorOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle sx={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>{t("swarm.editor.title")}</span>
          <Chip label={editorFilename} size="small" variant="outlined" />
        </DialogTitle>
        <DialogContent dividers>
          <Stack spacing={2} sx={{ mb: 3 }}>
            <Typography variant="body2" sx={{ color: "text.secondary" }}>
              {t("swarm.editor.aiHint")}
            </Typography>
            <Stack direction="row" spacing={1}>
              <TextField
                fullWidth
                size="small"
                placeholder={t("swarm.editor.aiPlaceholder")}
                value={aiPrompt}
                onChange={(e) => setAiPrompt(e.target.value)}
                disabled={isAiGenerating}
              />
              <Button 
                variant="outlined" 
                onClick={handleAiPlanBuilder}
                disabled={isAiGenerating || !aiPrompt.trim()}
                startIcon={isAiGenerating ? <CircularProgress size={16} /> : <SpeedIcon />}
                sx={{ whiteSpace: "nowrap" }}
              >
                {t("swarm.editor.aiSuggest")}
              </Button>
            </Stack>
          </Stack>

          <TextField
            label={t("swarm.editor.filename")}
            value={editorFilename}
            onChange={(e) => setEditorFilename(e.target.value)}
            fullWidth
            size="small"
            sx={{ mb: 2 }}
          />
          
          <TextField
            label={t("swarm.editor.content")}
            value={editorContent}
            onChange={(e) => setEditorContent(e.target.value)}
            fullWidth
            multiline
            rows={15}
            placeholder="# Title\n\n## Task 1..."
            sx={{ 
              fontFamily: "monospace",
              "& .MuiInputBase-input": { fontFamily: "monospace", fontSize: "0.85rem" }
            }}
          />
          
          <Box sx={{ mt: 1 }}>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              <Trans i18nKey="swarm.editor.formatHint" components={{ bold: <b /> }} />
            </Typography>
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setEditorOpen(false)} disabled={isSaving}>
            {t("swarm.editor.cancel")}
          </Button>
          <Button
            onClick={handleSavePlan}
            variant="contained"
            disabled={isSaving || !editorContent.trim()}
            startIcon={isSaving ? <CircularProgress size={18} /> : <EditIcon />}
          >
            {t("swarm.editor.saveToTemplates")}
          </Button>
        </DialogActions>
      </Dialog>

      {/* ─── Task View Dialog ───────────────────────────────────── */}
      <Dialog
        open={taskViewOpen}
        onClose={() => setTaskViewOpen(false)}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle sx={{ pb: 0 }}>
          <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
            <Typography variant="h6">{t("swarm.taskView.title", { id: taskViewData.taskId })}</Typography>
            <IconButton onClick={() => setTaskViewOpen(false)}>
              <CloseIcon />
            </IconButton>
          </Stack>
          <Tabs 
            value={taskViewData.tab} 
            onChange={(e, v) => {
              setTaskViewData(prev => ({ ...prev, tab: v }));
              if (v === 1 && !taskViewData.diff && !taskViewData.diffNote) {
                fetchDiff(taskViewData.swarmId, taskViewData.taskId);
              }
            }}
            sx={{ mt: 1 }}
          >
            <Tab label={t("swarm.taskView.logsTab")} icon={<LogsIcon />} iconPosition="start" />
            <Tab label={t("swarm.taskView.liveDiffTab")} icon={<BranchIcon />} iconPosition="start" />
          </Tabs>
        </DialogTitle>
        <DialogContent dividers>
          {taskViewData.tab === 0 && (
            <Box
              sx={{
                fontFamily: "monospace",
                fontSize: "0.8rem",
                whiteSpace: "pre-wrap",
                bgcolor: "background.default",
                p: 2,
                borderRadius: 1,
                maxHeight: 500,
                overflow: "auto",
                border: "1px solid",
                borderColor: "divider",
              }}
            >
              {taskViewData.logsNote === "loading"
                ? t("swarm.taskView.loadingLogs")
                : taskViewData.logsNote === "none"
                  ? t("swarm.taskView.noLogs")
                  : taskViewData.logs || t("swarm.taskView.noOutputYet")}
            </Box>
          )}

          {taskViewData.tab === 1 && (
            <Box>
              {isDiffLoading ? (
                <Stack sx={{ alignItems: "center", py: 4 }}>
                  <CircularProgress size={24} sx={{ mb: 1 }} />
                  <Typography variant="caption">{t("swarm.taskView.fetchingDiff")}</Typography>
                </Stack>
              ) : (
                <Box
                  sx={{
                    fontFamily: "monospace",
                    fontSize: "0.8rem",
                    whiteSpace: "pre-wrap",
                    bgcolor: "background.default",
                    color: "text.primary",
                    p: 2,
                    borderRadius: 1,
                    maxHeight: 500,
                    overflow: "auto",
                    border: "1px solid",
                    borderColor: "divider",
                    "& .diff-add": { color: "success.main" },
                    "& .diff-del": { color: "error.main" },
                    "& .diff-meta": { color: "info.main", fontWeight: "bold" },
                  }}
                >
                  {taskViewData.diffNote ? (
                    <div>
                      {taskViewData.diffNote === "failed"
                        ? t("swarm.taskView.diffFailed")
                        : t("swarm.taskView.noChanges")}
                    </div>
                  ) : taskViewData.diff.split("\n").map((line, i) => {
                    let className = "";
                    if (line.startsWith("+") && !line.startsWith("+++")) className = "diff-add";
                    else if (line.startsWith("-") && !line.startsWith("---")) className = "diff-del";
                    else if (line.startsWith("@@") || line.startsWith("diff --git")) className = "diff-meta";
                    
                    return (
                      <div key={i} className={className}>
                        {line || " "}
                      </div>
                    );
                  })}
                </Box>
              )}
              <Box sx={{ mt: 1, textAlign: "right" }}>
                <Button 
                  size="small" 
                  startIcon={<RefreshIcon />} 
                  onClick={() => fetchDiff(taskViewData.swarmId, taskViewData.taskId)}
                  disabled={isDiffLoading}
                >
                  {t("swarm.taskView.refreshDiff")}
                </Button>
              </Box>
            </Box>
          )}
        </DialogContent>
      </Dialog>

      <EntityContextMenu
        anchorPosition={itemMenu.anchorPosition}
        onClose={itemMenu.close}
        actions={itemMenu.isOpen ? itemMenuActions() : []}
      />
    </PageLayout>
  );
};


// ─── Swarm Card Component ────────────────────────────────────────────

const SwarmCard = ({
  swarm,
  expanded,
  onToggleExpand,
  onCancel,
  onMerge,
  onCleanup,
  onViewTask,
  onItemContextMenu,
  theme,
}) => {
  const { t } = useUiTranslation();
  const tasks = swarm.tasks || [];
  const isRunning = swarm.status === "running";
  const statusCounts = swarm.tasks_by_status || {};
  const elapsed = swarm.elapsed_seconds
    ? formatElapsed(swarm.elapsed_seconds)
    : "-";

  const doneCount =
    (statusCounts.done || 0) +
    (statusCounts.merged || 0);
  const totalCount = tasks.length;
  const progress = totalCount > 0 ? (doneCount / totalCount) * 100 : 0;

  return (
    <Paper
      onContextMenu={(e) => onItemContextMenu(e, { kind: "swarm", swarm })}
      sx={{
        border: "1px solid",
        borderColor: isRunning ? "primary.main" : "divider",
        overflow: "hidden",
      }}
    >
      {/* Header */}
      <Box
        sx={{
          p: 2,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          cursor: "pointer",
        }}
        onClick={onToggleExpand}
      >
        <Box sx={{ flex: 1 }}>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <Typography variant="subtitle2" sx={{ fontWeight: 600 }}>
              {swarm.swarm_id}
            </Typography>
            {swarm.flight_mode && (
              <Chip
                icon={<FlightIcon />}
                label={t("swarm.flightMode")}
                size="small"
                color="info"
                variant="outlined"
              />
            )}
            {swarm.repo_display && (
              <Tooltip title={t("swarm.card.repository")}>
                <Chip icon={<BranchIcon />} label={swarm.repo_display} size="small" variant="outlined" />
              </Tooltip>
            )}
            {isRunning && swarm.waiting_on && (
              <Chip label={t("swarm.card.waitingOn", { reason: swarm.waiting_on })}
                    size="small" color="warning" variant="outlined" />
            )}
            <Chip
              label={
                swarm.status === "failed" ? t("swarm.swarmStatus.failed") :
                swarm.status === "cancelled" ? t("swarm.taskStatus.cancelled") :
                isRunning ? t("swarm.swarmStatus.running") : t("swarm.swarmStatus.completed")
              }
              size="small"
              color={
                swarm.status === "failed" ? "error" :
                swarm.status === "cancelled" ? "warning" :
                isRunning ? "primary" : "default"
              }
              variant={isRunning ? "filled" : "outlined"}
            />
          </Stack>

          {/* Error message for failed swarms */}
          {swarm.error && (
            <Alert severity="error" variant="outlined" sx={{ mt: 1, py: 0 }}>
              <Typography variant="caption">{swarm.error}</Typography>
            </Alert>
          )}

          {/* Progress bar */}
          <Box sx={{ mt: 1, display: "flex", alignItems: "center", gap: 2 }}>
            <LinearProgress
              variant="determinate"
              value={progress}
              sx={{ flex: 1, height: 6, borderRadius: 3 }}
            />
            <Typography variant="caption" sx={{ color: "text.secondary", minWidth: 80 }}>
              {t("swarm.card.progress", { done: doneCount, total: totalCount })}
            </Typography>
          </Box>

          {/* Stats row */}
          <Stack direction="row" spacing={2} sx={{ mt: 1 }}>
            <StatChip icon={<TimeIcon />} label={elapsed} />
            {swarm.usage_reported && swarm.total_tokens > 0 && (
              <StatChip icon={<TokensIcon />} label={formatTokens(swarm.total_tokens)} />
            )}
            {swarm.usage_reported && swarm.total_cost_usd > 0 && (
              <StatChip icon={<CostIcon />} label={formatCost(swarm.total_cost_usd)} />
            )}
            <StatChip
              icon={<SpeedIcon />}
              label={t("swarm.card.activeAgents", { count: swarm.running_count || 0 })}
            />
            {swarm.disk_usage_mb > 0 && (
              <StatChip
                icon={<BranchIcon />}
                label={t("swarm.card.diskUsage", { size: swarm.disk_usage_mb })}
              />
            )}
          </Stack>
        </Box>

        <IconButton>
          {expanded ? <CollapseIcon /> : <ExpandIcon />}
        </IconButton>
      </Box>

      {/* Expanded task list */}
      <Collapse in={expanded}>
        <Divider />
        <Box sx={{ p: 2 }}>
          {/* Visual DAG: the graph keeps the browser's own right-click */}
          <Box sx={{ mb: 3 }} data-native-contextmenu>
            <Typography
              variant="caption"
              sx={{ color: "text.secondary", fontWeight: 600, mb: 1, display: "block" }}
            >
              {t("swarm.card.dependencyGraph")}
            </Typography>
            <SwarmGraph tasks={tasks} height={300} />
          </Box>

          {/* Actions */}
          <Stack direction="row" spacing={1} sx={{ mb: 2 }}>
            {isRunning && (
              <Button
                size="small"
                color="error"
                variant="outlined"
                startIcon={<CancelIcon />}
                onClick={() => onCancel(swarm.swarm_id)}
              >
                {t("swarm.actions.cancel")}
              </Button>
            )}
            {!isRunning && tasks.length > 0 && (
              <Button
                size="small"
                variant="outlined"
                startIcon={<MergeIcon />}
                onClick={() => onMerge(swarm.swarm_id)}
              >
                {t("swarm.actions.mergeAll")}
              </Button>
            )}
            {!isRunning && (
              <Button
                size="small"
                variant="outlined"
                startIcon={<CloseIcon />}
                onClick={() => onCleanup(swarm.swarm_id)}
              >
                {t("swarm.actions.cleanUp")}
              </Button>
            )}
          </Stack>

          {/* Task grid */}
          <Grid container spacing={1.5}>
            {tasks.map((task) => (
              <Grid key={task.id} size={{ xs: 12, sm: 6, md: 4 }}>
                <TaskCard
                  task={task}
                  swarmId={swarm.swarm_id}
                  usageReported={swarm.usage_reported}
                  onViewTask={onViewTask}
                  onItemContextMenu={onItemContextMenu}
                  theme={theme}
                />
              </Grid>
            ))}
          </Grid>
        </Box>
      </Collapse>
    </Paper>
  );
};


// ─── Task Card Component ─────────────────────────────────────────────

const TaskCard = ({ task, swarmId, usageReported, onViewTask, onItemContextMenu, _theme }) => {
  const { t } = useUiTranslation();
  const statuses = statusConfig();
  const cfg = statuses[task.status] || statuses.pending;

  return (
    <Card
      variant="outlined"
      onContextMenu={(e) => onItemContextMenu(e, { kind: "task", swarmId, task })}
      sx={{
        height: "100%",
        borderColor:
          task.status === "running"
            ? "primary.main"
            : task.status === "failed" || task.status === "timed_out"
              ? "error.main"
              : "divider",
      }}
    >
      <CardContent sx={{ pb: 1, "&:last-child": { pb: 1 } }}>
        <Stack
          direction="row"
          sx={{ justifyContent: "space-between", alignItems: "flex-start", mb: 0.5 }}
        >
          <Typography variant="body2" sx={{ fontWeight: 600, flex: 1 }}>
            {task.title}
          </Typography>
          <Chip
            icon={cfg.icon}
            label={cfg.label}
            size="small"
            color={cfg.color}
            variant="outlined"
          />
        </Stack>

        {task.backend_name && (
          <Typography variant="caption" sx={{ color: "text.secondary" }}>
            {task.backend_name} | {task.elapsed || "-"}
            {usageParts(usageReported, task.token_count, task.estimated_cost_usd)
              .map((part) => ` | ${part}`)
              .join("")}
          </Typography>
        )}

        {task.error && (
          <Alert severity="error" variant="outlined" sx={{ mt: 1, py: 0 }}>
            <Typography variant="caption">{task.error}</Typography>
          </Alert>
        )}
      </CardContent>
      <CardActions sx={{ pt: 0 }}>
        {VIEWABLE_TASK_STATUSES.includes(task.status) && (
          <Tooltip title={t("swarm.card.viewTaskDetail")}>
            <IconButton
              size="small"
              onClick={() => onViewTask(swarmId, task.id)}
            >
              <LogsIcon fontSize="small" />
            </IconButton>
          </Tooltip>
        )}
        {task.branch_name && (
          <Tooltip title={task.branch_name}>
            <Chip
              icon={<BranchIcon />}
              label={task.id}
              size="small"
              variant="outlined"
              sx={{ maxWidth: 150 }}
            />
          </Tooltip>
        )}
      </CardActions>
    </Card>
  );
};


// ─── Helpers ─────────────────────────────────────────────────────────

const StatChip = ({ icon, label }) => (
  <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
    {React.cloneElement(icon, {
      sx: { fontSize: 14, color: "text.secondary" },
    })}
    <Typography variant="caption" sx={{ color: "text.secondary" }}>
      {label}
    </Typography>
  </Stack>
);

// Token and cost figures are shown only when the agent CLI reported them for
// the run; a run that reported none shows no figure.
const formatTokens = (tokens) =>
  translate("swarm.usage.tokens", { tokens: tokens.toLocaleString() });
const formatCost = (usd) => (usd < 0.01 ? "<$0.01" : `$${usd.toFixed(2)}`);
const usageParts = (reported, tokens, costUsd) =>
  reported
    ? [tokens > 0 && formatTokens(tokens), costUsd > 0 && formatCost(costUsd)].filter(Boolean)
    : [];

const formatElapsed = (seconds) => {
  if (!seconds || seconds < 0) return "-";
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  if (mins > 0) return translate("swarm.elapsed.minutesSeconds", { minutes: mins, seconds: secs });
  return translate("swarm.elapsed.seconds", { seconds: secs });
};


export default SwarmPage;
