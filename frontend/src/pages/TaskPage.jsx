// frontend/src/pages/TaskPage.jsx
// Jobs: every job of every kind in one card, with the night shift over it.
// Scheduler tasks come from /api/tasks; batches, songs, films, training and
// the rest come from /api/jobs. Clicking a job opens the settings it ran with.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Alert, Box, Chip, MenuItem, Paper, Snackbar, TextField } from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import AssignmentOutlined from "@mui/icons-material/AssignmentOutlined";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import { createTask, deleteTask, getClients, getProjects, getTasks, getWebsite, updateTask } from "../api";
import { cancelJob, JOB_KINDS_FOR_JOBS_PAGE, listJobs, pauseJob, resumeJob } from "../api/jobsService";
import { scheduleJob, setNightShiftOrder, WHEN } from "../api/nightShiftService";
import { processTaskQueue, startTask } from "../api/taskService";
import { CardWorkspace } from "../components/board";
import EmptyState from "../components/common/EmptyState";
import EntityContextMenu from "../components/common/EntityContextMenu";
import { ContextualLoader } from "../components/common/LoadingStates";
import ImageJobModal from "../components/jobs/ImageJobModal";
import { isImageJob } from "../components/jobs/imageJob";
import JobSettingsModal from "../components/jobs/JobSettingsModal";
import JobsTable from "../components/jobs/JobsTable";
import { GROUPS, jobRows, matchesStatus, sortRows } from "../components/jobs/jobRows";
import { isFormJob, jobSummary } from "../components/jobs/jobSummary";
import NewJobDialog from "../components/jobs/NewJobDialog";
import NightShiftStrip from "../components/jobs/NightShiftStrip";
import { AtTimeDialog, toLocalInput } from "../components/jobs/ScheduleButton";
import VideoJobModal from "../components/jobs/VideoJobModal";
import { isVideoJob } from "../components/jobs/videoJob";
import PageLayout from "../components/layout/PageLayout";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import TaskActionModal from "../components/modals/TaskActionModal";
import ActionButton from "../components/settings/ui/ActionButton";
import ConfirmActionDialog from "../components/settings/ui/ConfirmActionDialog";
import DashboardStrip, { DashboardTile } from "../components/settings/ui/DashboardStrip";
import { useStatus } from "../contexts/StatusContext";
import useContextMenu from "../hooks/useContextMenu";
import useNightShift from "../hooks/useNightShift";
import { useUiTranslation } from "../i18n";
import { TASK_PARAMS } from "../utils/entityLinks";
import { parseServerTime } from "../utils/serverTime";
import { formatUiError } from "../utils/uiError";

const PER_KIND = 50;
const PAGE = 60;
// While something runs the list is re-read often; otherwise now and then, for
// jobs started from chat or another page.
const BUSY_POLL_MS = 10000;
const IDLE_POLL_MS = 60000;

const STATUS_FILTERS = ["all", "scheduled", "active", "completed", "failed"];

const isActive = (row) => GROUPS.active.includes(row.status);

const errorText = (err, fallback) =>
  formatUiError(err?.response?.data?.error) || err?.message || fallback || String(err);

const TaskPage = () => {
  const { t } = useUiTranslation();
  // Links from elsewhere (utils/entityLinks.js): show one project's, client's
  // or website's tasks, open one task, or start a new task for that entity.
  const [searchParams, setSearchParams] = useSearchParams();
  const projectFilter = searchParams.get(TASK_PARAMS.project);
  const clientFilter = searchParams.get(TASK_PARAMS.client);
  const websiteFilter = searchParams.get(TASK_PARAMS.website);
  const taskIdParam = searchParams.get(TASK_PARAMS.taskId);
  const wantsNewTask = searchParams.get(TASK_PARAMS.create) === "1";
  const dropParams = useCallback(
    (...names) =>
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          names.forEach((name) => next.delete(name));
          return next;
        },
        { replace: true },
      ),
    [setSearchParams],
  );
  const { activeModel, isLoadingModel, modelError } = useStatus();
  const nightShift = useNightShift();

  const [tasks, setTasks] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(null);
  const [jobsError, setJobsError] = useState(null);
  const [projects, setProjects] = useState([]);
  const [projectsError, setProjectsError] = useState(null);
  const [isSaving, setIsSaving] = useState(false);
  const [isProcessingQueue, setIsProcessingQueue] = useState(false);
  const [feedback, setFeedback] = useState({ open: false, message: "", severity: "info" });
  // What waits for ConfirmActionDialog: { title, description, facts?, keeps, confirmLabel, run }.
  const [pendingConfirm, setPendingConfirm] = useState(null);

  const [opened, setOpened] = useState(null); // the row whose settings are open
  const [newJob, setNewJob] = useState(null); // { type?, defaults? } while New Job is open
  const [atRow, setAtRow] = useState(null);

  const [statusFilter, setStatusFilter] = useState("all");
  const [kindFilter, setKindFilter] = useState("all");
  const [limit, setLimit] = useState(PAGE);

  // The linked client and website: undefined while loading, null if not found.
  const [linkedClient, setLinkedClient] = useState(undefined);
  const [linkedWebsite, setLinkedWebsite] = useState(undefined);

  const menu = useContextMenu();

  const say = useCallback((message, severity = "success") => setFeedback({ open: true, message, severity }), []);

  // Only the newest fetch may fill the list: a poll or a delayed refresh for the
  // old project filter can answer after the chip was removed.
  const tasksRequest = useRef(0);
  const fetchTasks = useCallback(async () => {
    const mine = ++tasksRequest.current;
    const stale = () => mine !== tasksRequest.current;
    try {
      const result = await getTasks(projectFilter);
      if (stale()) return;
      if (result.error) setError(formatUiError(result.error));
      else {
        setTasks(result);
        setError(null);
      }
    } catch (err) {
      if (!stale()) setError(err.message);
    } finally {
      if (!stale()) setLoaded(true);
    }
  }, [projectFilter]);

  const fetchJobs = useCallback(async () => {
    try {
      const result = await listJobs({ kinds: JOB_KINDS_FOR_JOBS_PAGE, limit: PER_KIND, perKind: true });
      setJobs(result?.jobs || []);
      setJobsError(null);
    } catch (err) {
      setJobsError(errorText(err));
    }
  }, []);

  const refreshRef = useRef(null);
  refreshRef.current = () => Promise.all([fetchTasks(), fetchJobs(), nightShift.refresh()]);
  const refresh = useCallback(() => refreshRef.current(), []);
  // The scheduler takes a job a moment after it is released.
  const refreshSoon = useCallback(() => setTimeout(() => refreshRef.current(), 1000), []);

  useEffect(() => {
    fetchTasks();
  }, [fetchTasks]);
  useEffect(() => {
    fetchJobs();
  }, [fetchJobs]);

  const fetchProjects = useCallback(async () => {
    try {
      const result = await getProjects();
      if (result.error) throw new Error(formatUiError(result.error));
      setProjects(result);
      setProjectsError(null);
    } catch (err) {
      setProjectsError(t("tasks.lookup.projectsFailed", { error: formatUiError(err) || t("tasks.lookup.requestFailed") }));
    }
  }, [t]);
  useEffect(() => {
    fetchProjects();
  }, [fetchProjects]);

  useEffect(() => {
    if (!clientFilter) {
      setLinkedClient(undefined);
      return undefined;
    }
    let live = true;
    setLinkedClient(undefined);
    getClients()
      .then((list) => {
        if (!live) return;
        const found = Array.isArray(list) ? list.find((c) => String(c.id) === String(clientFilter)) : null;
        setLinkedClient(found || null);
      })
      .catch(() => live && setLinkedClient(null));
    return () => {
      live = false;
    };
  }, [clientFilter]);

  useEffect(() => {
    if (!websiteFilter) {
      setLinkedWebsite(undefined);
      return undefined;
    }
    let live = true;
    setLinkedWebsite(undefined);
    getWebsite(websiteFilter)
      .then((site) => live && setLinkedWebsite(site?.id ? site : null))
      .catch(() => live && setLinkedWebsite(null));
    return () => {
      live = false;
    };
  }, [websiteFilter]);

  // ?new=1: a new job for the linked project, client or website, once their names are known.
  useEffect(() => {
    if (!wantsNewTask) return;
    if ((clientFilter && linkedClient === undefined) || (websiteFilter && linkedWebsite === undefined)) return;
    setNewJob({
      type: "file_generation",
      defaults: {
        project_id: projectFilter ? Number(projectFilter) : linkedWebsite?.project?.id ?? undefined,
        client_id: clientFilter ? Number(clientFilter) : linkedWebsite?.client_id ?? undefined,
        client_name: linkedClient?.name ?? linkedWebsite?.client?.name ?? undefined,
        website_id: websiteFilter ? Number(websiteFilter) : undefined,
      },
    });
    dropParams(TASK_PARAMS.create);
  }, [wantsNewTask, clientFilter, websiteFilter, projectFilter, linkedClient, linkedWebsite, dropParams]);

  const rows = useMemo(() => sortRows(jobRows(tasks, jobs, t)), [tasks, jobs, t]);

  // ?taskId=: open that job once the list is in.
  useEffect(() => {
    if (!taskIdParam || !loaded) return;
    const row = rows.find((item) => item.id === `task:${taskIdParam}`);
    if (row) setOpened(row);
    else say(t("tasks.notFound", { id: taskIdParam }), "warning");
    dropParams(TASK_PARAMS.taskId);
  }, [taskIdParam, loaded, rows, dropParams, say, t]);

  const busy = rows.some((row) => row.status === "running" || row.status === "queued");
  useEffect(() => {
    const timer = setInterval(() => {
      if (!document.hidden) refreshRef.current();
    }, busy ? BUSY_POLL_MS : IDLE_POLL_MS);
    return () => clearInterval(timer);
  }, [busy]);

  // --- what is on screen ---------------------------------------------------

  const linked = Boolean(projectFilter || clientFilter || websiteFilter);
  const inScope = useMemo(() => rows.filter((row) => {
    if (!linked) return true;
    const task = row.task;
    if (!task) return false;
    // Older tasks carry only the client's name or the website's URL.
    if (clientFilter && !(String(task.client_id ?? task.client_info?.id ?? "") === String(clientFilter)
      || (linkedClient?.name && task.client_name === linkedClient.name))) return false;
    if (websiteFilter && !(String(task.website_id ?? task.website_info?.id ?? "") === String(websiteFilter)
      || (linkedWebsite?.url && task.target_website === linkedWebsite.url))) return false;
    return true;
  }), [rows, linked, clientFilter, websiteFilter, linkedClient, linkedWebsite]);

  const matching = inScope.filter((row) => matchesStatus(row, statusFilter) && (kindFilter === "all" || row.kind === kindFilter));
  const shown = matching.slice(0, limit);

  const entityFilterLabel = [
    projectFilter && t("tasks.filter.project", {
      name: projects.find((p) => String(p.id) === String(projectFilter))?.name || `#${projectFilter}`,
    }),
    clientFilter && t("tasks.filter.client", { name: linkedClient?.name || `#${clientFilter}` }),
    websiteFilter && t("tasks.filter.website", { url: linkedWebsite?.url || `#${websiteFilter}` }),
  ].filter(Boolean).join(" · ");

  const countIn = (filter) => inScope.filter((row) => matchesStatus(row, filter)).length;
  const kindsPresent = [...new Map(inScope.map((row) => [row.kind, row.kindLabel]))]
    .sort((a, b) => a[1].localeCompare(b[1]));

  const scheduledTotal = countIn("scheduled");
  const queuedCount = inScope.filter((row) => row.status === "queued").length;
  const runningCount = inScope.filter((row) => row.status === "running").length;
  const dayStart = new Date().setHours(0, 0, 0, 0);
  const endedToday = (status) => inScope.filter((row) => row.status === status && row.time >= dayStart).length;
  const doneToday = endedToday("completed");
  const failedToday = endedToday("failed");

  const nightById = useMemo(() => Object.fromEntries(
    [...(nightShift.status?.waiting || []), ...(nightShift.status?.at || [])].map((row) => [row.id, row])), [nightShift.status]);

  // Waiting for a start nothing has asked for yet; a job with a job_id is already on its way.
  const unstarted = tasks.filter((task) =>
    ["pending", "queued"].includes(task.status) && !task.job_id && !task.cron_expression);

  // --- actions ----------------------------------------------------------------

  // Runs a change, then re-reads the list; a refusal is said and the list re-read all the same.
  const act = async (work, done) => {
    try {
      await work();
      if (done) say(done);
    } catch (err) {
      say(errorText(err), "error");
    }
    await refresh();
  };

  const processQueue = async () => {
    setIsProcessingQueue(true);
    try {
      await processTaskQueue();
      say(t("tasks.queue.started"));
      refreshSoon();
    } catch (err) {
      say(t("tasks.queue.failed", { error: err.message }), "error");
    } finally {
      setIsProcessingQueue(false);
    }
  };

  const saveTask = async (taskId, data) => {
    setIsSaving(true);
    try {
      const result = taskId ? await updateTask(taskId, data) : await createTask(data);
      if (result?.error) throw new Error(formatUiError(result.error));
      say(t(taskId ? "tasks.updated" : "tasks.created"));
      refresh();
      return result || { id: taskId };
    } catch (err) {
      say(t("tasks.saveFailed", { error: err.message }), "error");
      throw err;
    } finally {
      setIsSaving(false);
    }
  };

  const runRow = async (row) => {
    try {
      if (row.status === "waiting") {
        await scheduleJob(row.task.id, { when: WHEN.NOW });
      } else {
        const result = await startTask(row.task.id);
        if (result?.error) throw new Error(formatUiError(result.error));
      }
      say(t("tasks.start.started", { name: row.title }));
    } catch (err) {
      say(t("tasks.start.failed", { error: errorText(err) }), "error");
    }
    refresh();
    refreshSoon();
  };

  const canStop = (row) => isActive(row) && (row.task ? Boolean(row.task.job_id) : Boolean(row.job.cancellable));

  const stopRow = (row) => setPendingConfirm({
    title: t("jobs.row.stopTitle"),
    description: t("jobs.row.stopDescription", { name: row.title }),
    keeps: t("jobs.row.stopKeeps"),
    confirmLabel: t("jobs.row.stop"),
    run: () => act(async () => {
      const result = await cancelJob(row.id);
      if (!result?.cancelled) throw new Error(result?.reason || t("tasks.media.cancelRefused"));
    }, t("tasks.stop.stopped", { name: row.title })),
  });

  // Pause keeps a batch and its finished clips; a running one stops after the clip in progress.
  const pauseRow = (row, paused) => act(async () => {
    const result = await (paused ? pauseJob(row.id) : resumeJob(row.id));
    if (!(paused ? result?.paused : result?.resumed)) throw new Error(result?.reason || t("tasks.video.pauseRefused"));
  }, t(paused ? (row.status === "running" ? "tasks.video.pausing" : "tasks.video.paused") : "tasks.video.resumed"));

  const deleteOne = (row) => act(async () => {
    const result = await deleteTask(row.task.id);
    if (result?.error) throw new Error(formatUiError(result.error));
  }, t("tasks.deleted"));

  const confirmDelete = (row) => setPendingConfirm(row.status === "waiting" ? {
    title: t("jobs.nightShift.removeTitle"),
    description: t("jobs.nightShift.removeDescription", { name: row.title }),
    keeps: t("jobs.nightShift.removeKeeps"),
    confirmLabel: t("jobs.nightShift.remove"),
    run: () => deleteOne(row),
  } : {
    title: t("tasks.delete.title"),
    description: t("tasks.delete.description", { name: row.title }),
    keeps: t("tasks.delete.keeps"),
    confirmLabel: t("tasks.delete.confirm"),
    run: () => deleteOne(row),
  });

  const confirmDeleteAll = () => setPendingConfirm({
    title: t("tasks.clear.title"),
    description: t("tasks.clear.description"),
    facts: [{ label: t("tasks.clear.tasksFact"), value: tasks.length }],
    keeps: t("tasks.clear.keeps"),
    confirmLabel: t("tasks.clear.confirm"),
    run: () => act(async () => {
      setIsSaving(true);
      try {
        const results = await Promise.all(tasks.map((task) => deleteTask(task.id)));
        const refused = results.find((result) => result?.error);
        if (refused) throw new Error(t("tasks.clear.failed", { error: formatUiError(refused.error) }));
      } finally {
        setIsSaving(false);
      }
    }, t("tasks.clear.done", { count: tasks.length })),
  });

  const menuFor = (row) => {
    const { task, job } = row;
    const waiting = row.status === "waiting";
    const timed = waiting && !task.cron_expression;
    const pausable = job?.metadata?.pausable;
    const resumable = job?.metadata?.resumable;
    return [
      {
        label: t(waiting ? "tasks.menu.edit" : isActive(row) ? "jobs.row.settings" : "jobs.row.again"),
        onClick: () => setOpened(row),
      },
      timed && { label: t("jobs.nightShift.runNow"), onClick: () => runRow(row), dividerBefore: true },
      task && row.status === "queued" && !task.job_id && { label: t("tasks.menu.start"), onClick: () => runRow(row) },
      timed && task.schedule_type !== WHEN.NIGHT_SHIFT && {
        label: t("jobs.nightShift.add"), onClick: () => act(() => scheduleJob(task.id, { when: WHEN.NIGHT_SHIFT })),
      },
      timed && { label: t("jobs.nightShift.atMenu"), onClick: () => setAtRow(row) },
      timed && [WHEN.NIGHT_SHIFT, WHEN.AT].includes(task.schedule_type) && {
        label: t("jobs.row.hold"), onClick: () => act(() => scheduleJob(task.id, { when: WHEN.HOLD })),
      },
      pausable && { label: t("tasks.video.pause"), onClick: () => pauseRow(row, true) },
      resumable && {
        label: t(job.metadata.pause_requested ? "tasks.video.keepGoing" : "tasks.video.resume"),
        onClick: () => pauseRow(row, false),
      },
      canStop(row) && { label: t("jobs.row.stop"), onClick: () => stopRow(row), dividerBefore: true },
      task && !isActive(row) && {
        label: t(waiting ? "jobs.nightShift.remove" : "common.delete"),
        onClick: () => confirmDelete(row),
        dividerBefore: true,
        color: "error.main",
      },
    ];
  };

  const closeOpened = () => setOpened(null);
  const openedTask = opened?.task || null;
  const editor = !opened ? null
    : openedTask && isVideoJob(openedTask) ? "video"
      : openedTask && isImageJob(openedTask) ? "image"
        : openedTask && isFormJob(openedTask) ? "form" : "settings";
  const removeOpened = openedTask ? () => {
    const row = opened;
    closeOpened();
    confirmDelete(row);
  } : undefined;
  const taskModalProps = { onSave: saveTask, isSaving, onTaskCreated: refreshSoon };

  return (
    <PageLayout
      title={t("tasks.title")}
      variant="standard"
      actions={
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          {unstarted.length > 0 && (
            <ActionButton startIcon={<PlayArrowIcon />} onClick={processQueue} loading={isProcessingQueue}>
              {t("tasks.runQueue", { count: unstarted.length })}
            </ActionButton>
          )}
        </Box>
      }
      modelStatus
      activeModel={isLoadingModel ? t("common.loading") : modelError ? t("common.error") : activeModel}
    >
      <PagePrimaryAction>
        <ActionButton startIcon={<AddIcon />} onClick={() => setNewJob({})} disabled={isSaving} data-testid="new-job">
          {t("tasks.newJob")}
        </ActionButton>
      </PagePrimaryAction>
      <Box
        onContextMenu={(e) => menu.open(e, null)}
        sx={{ flex: 1, display: "flex", flexDirection: "column", minHeight: 0 }}
      >
        <Snackbar
          open={feedback.open}
          autoHideDuration={4000}
          onClose={(_event, reason) => reason !== "clickaway" && setFeedback((prev) => ({ ...prev, open: false }))}
          anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
        >
          <Alert
            onClose={() => setFeedback((prev) => ({ ...prev, open: false }))}
            severity={feedback.severity}
            variant="filled"
            sx={{ width: "100%" }}
          >
            {feedback.message}
          </Alert>
        </Snackbar>

        {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
        {jobsError && <Alert severity="error" sx={{ mb: 2 }}>{t("jobs.page.partFailed", { error: jobsError })}</Alert>}
        {projectsError && (
          <Alert
            severity="warning"
            sx={{ mb: 2 }}
            action={<ActionButton kind="link" onClick={fetchProjects}>{t("common.retry")}</ActionButton>}
          >
            {projectsError}.
          </Alert>
        )}

        <ConfirmActionDialog
          open={Boolean(pendingConfirm)}
          title={pendingConfirm?.title || ""}
          description={pendingConfirm?.description}
          facts={pendingConfirm?.facts || []}
          keeps={pendingConfirm?.keeps}
          confirmLabel={pendingConfirm?.confirmLabel}
          onConfirm={() => {
            const run = pendingConfirm?.run;
            setPendingConfirm(null);
            run?.();
          }}
          onClose={() => setPendingConfirm(null)}
        />

        {editor === "video" && (
          <VideoJobModal open task={openedTask} onClose={closeOpened} onSaved={refresh} onRemove={removeOpened} />
        )}
        {editor === "image" && (
          <ImageJobModal open task={openedTask} onClose={closeOpened} onSaved={refresh} onRemove={removeOpened} />
        )}
        {editor === "settings" && (
          <JobSettingsModal row={opened} onClose={closeOpened} onSaved={refresh} onRemove={removeOpened} />
        )}
        {editor === "form" && (
          <TaskActionModal open taskData={openedTask} onClose={closeOpened} {...taskModalProps} />
        )}
        <NewJobDialog
          open={Boolean(newJob)}
          initialType={newJob?.type}
          defaults={newJob?.defaults}
          onClose={() => setNewJob(null)}
          onSaved={() => {
            say(t("tasks.created"));
            refresh();
            refreshSoon();
          }}
          taskModalProps={taskModalProps}
        />
        <AtTimeDialog
          open={Boolean(atRow)}
          initial={atRow?.task?.due_date ? toLocalInput(parseServerTime(atRow.task.due_date, "utc")) : undefined}
          onClose={() => setAtRow(null)}
          onPick={(at) => {
            const row = atRow;
            setAtRow(null);
            act(() => scheduleJob(row.task.id, { when: WHEN.AT, at }));
          }}
        />

        <DashboardStrip>
          <DashboardTile
            label={t("jobs.page.tiles.scheduled")}
            value={scheduledTotal}
            sub={scheduledTotal > 0 ? t("jobs.page.tiles.scheduledSub", {
              night: nightShift.status?.waiting?.length || 0,
              timed: nightShift.status?.at?.length || 0,
              held: nightShift.status?.held?.length || 0,
            }) : undefined}
            tone={scheduledTotal > 0 ? "ok" : "off"}
            onClick={() => setStatusFilter("scheduled")}
          />
          <DashboardTile
            label={t("jobs.page.tiles.running")}
            value={runningCount}
            sub={queuedCount > 0 ? t("jobs.page.tiles.runningSub", { count: queuedCount }) : undefined}
            tone={runningCount > 0 ? "ok" : "off"}
            onClick={() => setStatusFilter("active")}
          />
          <DashboardTile
            label={t("jobs.page.tiles.doneToday")}
            value={doneToday}
            tone={doneToday > 0 ? "ok" : "off"}
            onClick={() => setStatusFilter("completed")}
          />
          <DashboardTile
            label={t("jobs.page.tiles.failedToday")}
            value={failedToday}
            sub={failedToday > 0 ? t("jobs.page.tiles.failedSub") : undefined}
            tone={failedToday > 0 ? "error" : "off"}
            onClick={() => setStatusFilter("failed")}
          />
        </DashboardStrip>

        <CardWorkspace
          boardKey="jobs"
          version={4}
          cards={[{
            id: "jobs",
            title: t("tasks.title"),
            layout: { x: 0, y: 0, w: 175, h: 100 },
            body: (
              <Box sx={{ p: 1.5 }}>
                <NightShiftStrip
                  status={nightShift.status}
                  error={nightShift.error}
                  act={act}
                  titleOf={(job) => {
                    const task = tasks.find((item) => item.id === job.id);
                    return task ? jobSummary(task, t).title : null;
                  }}
                />
                <Box sx={{ display: "flex", gap: 1, mb: 1, flexWrap: "wrap", alignItems: "center" }}>
                  <TextField
                    select
                    size="small"
                    label={t("tasks.filter.status")}
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value)}
                    data-testid="job-status-filter"
                    sx={{ minWidth: 170 }}
                  >
                    {STATUS_FILTERS.map((value) => (
                      <MenuItem key={value} value={value}>{`${t(`jobs.page.filter.${value}`)} (${countIn(value)})`}</MenuItem>
                    ))}
                  </TextField>
                  <TextField
                    select
                    size="small"
                    label={t("tasks.typeFilter.label")}
                    value={kindsPresent.some(([kind]) => kind === kindFilter) ? kindFilter : "all"}
                    onChange={(e) => setKindFilter(e.target.value)}
                    data-testid="job-type-filter"
                    sx={{ minWidth: 170 }}
                  >
                    <MenuItem value="all">{t("jobs.page.allKinds")}</MenuItem>
                    {kindsPresent.map(([kind, label]) => <MenuItem key={kind} value={kind}>{label}</MenuItem>)}
                  </TextField>
                  {entityFilterLabel && (
                    <Chip
                      label={entityFilterLabel}
                      size="small"
                      color="primary"
                      onDelete={() => dropParams(TASK_PARAMS.project, TASK_PARAMS.client, TASK_PARAMS.website)}
                    />
                  )}
                </Box>

                {!loaded ? (
                  <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
                    <ContextualLoader loading message={t("tasks.loading")} showProgress={false} inline />
                  </Box>
                ) : matching.length === 0 ? (
                  <Paper sx={{ p: 4, textAlign: "center", borderRadius: 3 }}>
                    <EmptyState
                      icon={<AssignmentOutlined />}
                      title={inScope.length === 0 ? t("tasks.emptyTitle") : t("tasks.emptyFilteredTitle")}
                      description={inScope.length === 0 ? t("tasks.emptyDescription") : t("tasks.emptyFilteredDescription")}
                    />
                    {inScope.length > 0 && (
                      <Box sx={{ mt: 2 }}>
                        <ActionButton onClick={() => { setStatusFilter("all"); setKindFilter("all"); }}>
                          {t("tasks.clearFilters")}
                        </ActionButton>
                      </Box>
                    )}
                  </Paper>
                ) : (
                  <JobsTable
                    rows={shown}
                    night={nightById}
                    onOpen={setOpened}
                    onRun={runRow}
                    onStop={stopRow}
                    onMenu={menu.open}
                    onReorder={(ids) => act(() => setNightShiftOrder(ids))}
                    canStop={canStop}
                  />
                )}

                {loaded && (matching.length > shown.length || tasks.length > 0) && (
                  <Box sx={{ display: "flex", justifyContent: "space-between", mt: 1.5 }}>
                    {matching.length > shown.length ? (
                      <ActionButton onClick={() => setLimit((n) => n + PAGE)}>
                        {t("jobs.page.showMore", { count: matching.length - shown.length })}
                      </ActionButton>
                    ) : <span />}
                    {tasks.length > 0 && (
                      <ActionButton kind="link" onClick={confirmDeleteAll} disabled={isSaving}>
                        {t("tasks.clear.title")}
                      </ActionButton>
                    )}
                  </Box>
                )}
              </Box>
            ),
          }]}
        />
      </Box>

      <EntityContextMenu
        anchorPosition={menu.anchorPosition}
        onClose={menu.close}
        actions={menu.payload ? menuFor(menu.payload) : [
          { label: t("tasks.newJob"), icon: <AddIcon fontSize="small" />, onClick: () => setNewJob({}) },
        ]}
      />
    </PageLayout>
  );
};

export default TaskPage;
