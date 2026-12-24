import React, { useEffect, useMemo, useState, useCallback, useRef } from "react";
import { Link as RouterLink, useSearchParams } from "react-router-dom";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  Divider,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  LinearProgress,
  Link,
  List,
  ListItemButton,
  ListItemText,
  Menu,
  MenuItem,
  Paper,
  Popover,
  Select,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import { OpportunityList, OpportunityDetail, useOpportunityInbox } from "../components/outreach/OpportunityInbox";
import { useDraftQueue } from "../components/outreach/useDraftQueue";
import PageLayout from "../components/layout/PageLayout";
import { PagePrimaryAction } from "../components/layout/PageStatus";
import CloseIcon from "@mui/icons-material/Close";
import RefreshIcon from "@mui/icons-material/Refresh";
import SendIcon from "@mui/icons-material/Send";
import CheckCircleOutlineIcon from "../components/common/CheckCircleOutlineIcon";
import ErrorOutlineIcon from "@mui/icons-material/ErrorOutlineOutlined";
import RadioButtonUncheckedIcon from "@mui/icons-material/RadioButtonUnchecked";
import OpenInNewIcon from "@mui/icons-material/OpenInNew";
import PowerSettingsNewIcon from "@mui/icons-material/PowerSettingsNew";
import StopCircleIcon from "@mui/icons-material/StopCircle";
import AddCommentIcon from "@mui/icons-material/AddComment";
import AddIcon from "@mui/icons-material/Add";
import EditIcon from "@mui/icons-material/Edit";
import SaveIcon from "@mui/icons-material/Save";
import AutoAwesomeIcon from "@mui/icons-material/AutoAwesome";
import PlayArrowIcon from "@mui/icons-material/PlayArrow";
import TravelExploreIcon from "@mui/icons-material/TravelExplore";
import * as outreachApi from "../api/outreachService";
import TypingRhythmCard from "../components/outreach/TypingRhythmCard";
import MaterialsCard from "../components/outreach/MaterialsCard";
import OutreachDraftImage from "../components/outreach/OutreachDraftImage";
import PostDetail from "../components/outreach/PostDetail";
import QueuedDraftState from "../components/outreach/QueuedDraftState";
import { POST_HISTORY_FILTER, postKey, usePosts } from "../components/outreach/usePosts";
import SocialAccountsDialog from "../components/social/SocialAccountsDialog";
import PublishModal from "../components/modals/PublishModal";
import { StatusPill } from "../components/settings/ui";
import { STATUS_TONE as POST_STATUS_TONE, statusLabel as postStatusLabel } from "../components/social/platformRules";
import { CardWorkspace, groupCards } from "../components/board";
import ChoiceChips from "../components/settings/ui/ChoiceChips";
import ConfirmActionDialog from "../components/settings/ui/ConfirmActionDialog";
import { AtTimeDialog } from "../components/jobs/ScheduleButton";
import { NIGHT_SHIFT_CHANGED_EVENT, WHEN } from "../api/nightShiftService";
import { translate, uiLocale, useUiTranslation, Trans } from "../i18n";
import { onDataChanged } from "../api/liveChanges";
import {
  desktopNotificationsAvailable,
  desktopNotificationsGranted,
  requestDesktopNotifications,
  usePendingApprovals,
} from "../hooks/usePendingApprovals";
import { draftWords, linkedItem, shareDraftText, shareParts, swapLink } from "../utils/outreachDraftText";
import { fullDateTime, relativeAge } from "../utils/relativeAge";

// Per-platform character soft-caps used by the pre-flight panel.
// Sources: reddit (10000 comment), youtube (~10000), discord (2000),
// facebook (~5000), internal note (no cap — display only).
const platformLimits = () => ({
  reddit: { max: 10000, label: translate("outreach.limits.reddit") },
  reddit_share: { max: 300, label: translate("outreach.limits.redditShare") },
  youtube: { max: 10000, label: translate("outreach.limits.youtube") },
  discord: { max: 2000, label: translate("outreach.limits.discord") },
  facebook: { max: 5000, label: translate("outreach.limits.facebook") },
  internal: { max: 0, label: translate("outreach.limits.internal") },
});

const toneOptions = () => [
  { value: "default", label: translate("outreach.tones.default") },
  { value: "engaging", label: translate("outreach.tones.engaging") },
  { value: "technical", label: translate("outreach.tones.technical") },
  { value: "casual", label: translate("outreach.tones.casual") },
  { value: "formal", label: translate("outreach.tones.formal") },
  { value: "humorous", label: translate("outreach.tones.humorous") },
];

// How an approved draft goes out (backend platforms.py, also in status.posting_modes):
// "watched" = posts on its own from the posting queue, one at a time, through the
// agent's browser; "bot" = the Discord bot sends it; null = the
// queue is the only output, flagged in the modal so that is no surprise. X and
// LinkedIn are not offered: outreach never posts to them (a person's own
// LinkedIn posts go through a connected account).
const platformOptions = () => [
  { value: "reddit", label: translate("outreach.platforms.reddit"), posts: "watched" },
  { value: "youtube", label: translate("outreach.platforms.youtube"), posts: "watched" },
  { value: "discord", label: translate("outreach.platforms.discord"), posts: "bot" },
  { value: "facebook", label: translate("outreach.platforms.facebook"), posts: "watched" },
  { value: "internal", label: translate("outreach.platforms.internal"), posts: null },
];

// Terminal statuses the History panel lists ("all" shows these together).
const HISTORY_STATUSES = ["posted", "aborted", "rejected", "unsupported"];

const VIEWS = ["waiting", "queue", "history", "opportunities"];

// When Clear was last pressed on the History view; posts to connected accounts
// finished before it stay hidden in this browser. (Outreach rows are hidden by
// the server.) The key predates the move of these posts from the Outreach page.
const POSTS_CLEARED_KEY = "guaardvark-approvals-history-cleared-at";
const readPostsCleared = () => {
  try {
    return Number(window.localStorage.getItem(POSTS_CLEARED_KEY)) || 0;
  } catch {
    return 0;
  }
};

const STATUS_COLORS = { posted: "success", approved: "success", aborted: "error", unsupported: "warning" };

// "last 5 minutes ago", "last 3 hours ago", "last 52 days ago".
const lastPostAgo = (t, seconds) => {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return t("outreach.header.lastPost", { count: minutes, minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("outreach.header.lastPostHours", { count: hours });
  return t("outreach.header.lastPostDays", { count: Math.floor(hours / 24) });
};

// Labels for the audit statuses shown as chips; any other status shows as sent.
const statusLabels = () => ({
  posted: translate("outreach.statuses.posted"),
  aborted: translate("outreach.statuses.aborted"),
  rejected: translate("outreach.statuses.rejected"),
  unsupported: translate("outreach.statuses.unsupported"),
  all: translate("outreach.statuses.all"),
  drafted: translate("outreach.statuses.drafted"),
  approved: translate("outreach.statuses.approved"),
});

const CHAT_EXAMPLES = [
  "comment on youtube videos about local LLMs",
  "find reddit threads about image generation and draft replies",
  "/outreach youtube <topic>",
  "/outreach status",
];

// The "What you promote" form, as the page edits it. Keywords are typed as
// one comma-separated line per feature and split on save.
const EMPTY_PROFILE_FORM = {
  name: "",
  pitch: "",
  site_url: "",
  repo_url: "",
  account_handle: "",
  videos: [],
  features: [],
};

function profileToForm(p) {
  return {
    ...EMPTY_PROFILE_FORM,
    ...(p || {}),
    videos: (p?.videos || []).map((v) => ({ label: v.label || "", url: v.url || "" })),
    features: (p?.features || []).map((f) => ({
      key: f.key || "",
      blurb: f.blurb || "",
      keywords: (f.keywords || []).join(", "),
    })),
  };
}

function formToProfile(form) {
  return {
    ...form,
    features: form.features.map((f) => ({
      ...f,
      keywords: f.keywords.split(",").map((k) => k.trim()).filter(Boolean),
    })),
  };
}

function countWords(text) {
  if (!text) return 0;
  return text.trim().split(/\s+/).filter(Boolean).length;
}

function extractUrls(text) {
  if (!text) return [];
  const re = /https?:\/\/[^\s)]+/g;
  return text.match(re) || [];
}

function formatGate(passed) {
  if (passed === null || passed === undefined) return <RadioButtonUncheckedIcon fontSize="small" sx={{ opacity: 0.5 }} />;
  return passed
    ? <CheckCircleOutlineIcon fontSize="small" color="success" />
    : <ErrorOutlineIcon fontSize="small" color="warning" />;
}

const OutreachPage = () => {
  const { t } = useUiTranslation();
  const [status, setStatus] = useState(null);

  const [selected, setSelected] = useState(null);
  const [modalError, setModalError] = useState(null);
  // The words being edited. A link post (share) is edited as its title and
  // its text and stored back as one document; `draft` is then the text.
  const [draft, setDraft] = useState("");
  const [draftTitle, setDraftTitle] = useState("");
  // Which drafts the list shows: "waiting" (for approval), "queue" (approved,
  // posting on their own) or "history".
  const [searchParams, setSearchParams] = useSearchParams();
  const [view, setView] = useState(() => (VIEWS.includes(searchParams.get("view")) ? searchParams.get("view") : "waiting"));
  // Posts to connected accounts share these lists with the outreach drafts.
  const posts = usePosts();
  const [selectedPostId, setSelectedPostId] = useState(null);
  const selectedPost = posts.records.find((r) => r.id === selectedPostId) || null;
  const [newAnchor, setNewAnchor] = useState(null);
  // A desktop notification when a draft or a post starts waiting for approval.
  const [notifyEnabled, setNotifyEnabled] = useState(desktopNotificationsGranted);
  const { watched } = usePendingApprovals({ notify: notifyEnabled });
  const handleToggleNotify = async (checked) => {
    if (!checked) {
      setNotifyEnabled(false);
      return;
    }
    const granted = await requestDesktopNotifications();
    setNotifyEnabled(granted);
    if (!granted) setError(t("approvals.notifyBlocked"));
  };
  const [composingPost, setComposingPost] = useState(false);
  // ?accounts=1 opens the accounts dialog, so a link from elsewhere can.
  const accountsOpen = searchParams.get("accounts") === "1";
  const setAccountsOpen = (open) => {
    const next = new URLSearchParams(searchParams);
    if (open) next.set("accounts", "1");
    else next.delete("accounts");
    setSearchParams(next, { replace: true });
  };
  // Clear on the History view also hides the posts finished before it, in this browser.
  const [postsClearedAt, setPostsClearedAt] = useState(readPostsCleared);
  // The materials bin, and the item this draft shares when a person changed
  // the picker's choice: undefined = as picked, null = no link, else the item.
  const [bin, setBin] = useState([]);
  const [materialChoice, setMaterialChoice] = useState(undefined);
  const [insertAnchor, setInsertAnchor] = useState(null);
  const [moreOpen, setMoreOpen] = useState(false);
  const [tone, setTone] = useState("default");
  const [platform, setPlatform] = useState("reddit");
  const [snippets, setSnippets] = useState(null);
  const [profile, setProfile] = useState(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [profileForm, setProfileForm] = useState(EMPTY_PROFILE_FORM);
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileError, setProfileError] = useState(null);

  const [loadingSnippets, setLoadingSnippets] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [info, setInfo] = useState(null);
  const [passTopics, setPassTopics] = useState("");
  const [lastTaskId, setLastTaskId] = useState(null);
  const [killConfirmOpen, setKillConfirmOpen] = useState(false);
  const [postingStopConfirmOpen, setPostingStopConfirmOpen] = useState(false);

  // Citation tool
  const [citationUrl, setCitationUrl] = useState("");
  const [citationMeta, setCitationMeta] = useState(null);
  const [citationLoading, setCitationLoading] = useState(false);

  // New-draft modal — manual entry path. Cron jobs feed the queue automatically;
  // this lets a human kick off a one-off draft for a specific URL/topic.
  const [newDraftOpen, setNewDraftOpen] = useState(false);
  const [ndPlatform, setNdPlatform] = useState("reddit");
  const [ndAction, setNdAction] = useState("comment");
  const [ndUrl, setNdUrl] = useState("");
  const [ndThreadId, setNdThreadId] = useState("");
  const [ndContext, setNdContext] = useState("");
  const [ndBody, setNdBody] = useState("");
  const [ndGrade, setNdGrade] = useState(null);
  const [ndBusy, setNdBusy] = useState(false);
  // /draft-comment already inserts a queue row when seeding. Stash its id so
  // Save updates that row instead of creating a duplicate.
  const [ndSeededId, setNdSeededId] = useState(null);
  const [ndScouting, setNdScouting] = useState(false);
  // The refresh after a pass; one at a time, and none after leaving the page.
  const passRefreshRef = useRef(null);
  useEffect(() => () => clearTimeout(passRefreshRef.current), []);

  const fetchStatus = useCallback(async () => {
    try {
      setStatus(await outreachApi.fetchStatus());
    } catch (e) {
      setError(t("outreach.errors.statusFetch", { error: e.message }));
    }
  }, []);

  const queueError = useCallback((e) => setError(t("outreach.errors.queueFetch", { error: e.message })), [t]);
  const approvedError = useCallback((e) => setError(t("outreach.errors.approvedFetch", { error: e.message })), [t]);
  const waitingList = useDraftQueue("queue", queueError);
  const approvedList = useDraftQueue("approved", approvedError);
  const { rows: queue, refresh: fetchQueue } = waitingList;
  const { rows: approved, refresh: fetchApproved } = approvedList;
  const activeList = view === "waiting" ? waitingList : approvedList;
  const draftCount = waitingList.total + approvedList.total;

  const fetchBin = useCallback(async () => {
    try {
      const out = await outreachApi.fetchMaterials();
      setBin(out?.items || []);
    } catch {
      // An older backend has no bin; drafts then show no item to change.
      setBin([]);
    }
  }, []);

  // History: terminal-state audit rows (HISTORY_STATUSES). Read-only —
  // gives the user a click-through receipt for every comment that actually
  // landed (or didn't) so they can verify or audit afterward. The queue panel
  // above only shows status='drafted'; this fills the gap on the other end.
  const [history, setHistory] = useState([]);
  const [historyFilter, setHistoryFilter] = useState("posted");  // one of HISTORY_STATUSES, or 'all'
  const [loadingHistory, setLoadingHistory] = useState(false);

  const fetchHistory = useCallback(async () => {
    setLoadingHistory(true);
    try {
      const rows = await outreachApi.fetchAudit(200, { hideCleared: true });
      setHistory(Array.isArray(rows) ? rows : []);
    } catch (e) {
      console.warn(`history fetch failed: ${e.message}`);
      setError(t("outreach.errors.historyFetch", { error: e.message }));
    } finally {
      setLoadingHistory(false);
    }
  }, []);

  const fetchSnippets = useCallback(async () => {
    setLoadingSnippets(true);
    try {
      setSnippets(await outreachApi.fetchSnippets());
    } catch (e) {
      setError(t("outreach.errors.snippetsFetch", { error: e.message }));
    } finally {
      setLoadingSnippets(false);
    }
  }, []);

  const fetchProfile = useCallback(async () => {
    try {
      const out = await outreachApi.fetchProfile();
      setProfile(out?.profile || null);
    } catch (e) {
      setError(t("outreach.errors.profileFetch", { error: e.message }));
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    fetchQueue();
    fetchApproved();
    fetchSnippets();
    fetchProfile();
    fetchHistory();
    fetchBin();
    const t = setInterval(() => {
      fetchStatus();
      fetchQueue();
      fetchApproved();
      fetchHistory();
    }, 15000);
    return () => clearInterval(t);
  }, [fetchStatus, fetchQueue, fetchApproved, fetchSnippets, fetchProfile, fetchHistory, fetchBin]);

  // A draft approved, rejected or posted anywhere moves between these lists
  // at once; the timer above covers a backend that announces nothing.
  useEffect(
    () =>
      onDataChanged(["outreach", "outreach_post"], () => {
        fetchStatus();
        fetchQueue();
        fetchApproved();
        fetchHistory();
      }),
    [fetchStatus, fetchQueue, fetchApproved, fetchHistory],
  );

  const profileConfigured = Boolean(profile?.name && profile?.pitch);

  const openProfileDialog = () => {
    setProfileForm(profileToForm(profile));
    setProfileError(null);
    setProfileOpen(true);
  };

  const setProfileField = (field, value) => {
    setProfileForm((prev) => ({ ...prev, [field]: value }));
  };

  const setProfileRow = (list, index, field, value) => {
    setProfileForm((prev) => ({
      ...prev,
      [list]: prev[list].map((row, i) => (i === index ? { ...row, [field]: value } : row)),
    }));
  };

  const addProfileRow = (list, row) => {
    setProfileForm((prev) => ({ ...prev, [list]: [...prev[list], row] }));
  };

  const removeProfileRow = (list, index) => {
    setProfileForm((prev) => ({ ...prev, [list]: prev[list].filter((_, i) => i !== index) }));
  };

  const handleSaveProfile = async () => {
    setProfileBusy(true);
    setProfileError(null);
    try {
      const out = await outreachApi.saveProfile(formToProfile(profileForm));
      setProfile(out?.profile || null);
      setProfileOpen(false);
      setInfo(out?.configured
        ? t("outreach.info.profileSaved")
        : t("outreach.info.profileSavedIncomplete"));
      await fetchSnippets();
    } catch (e) {
      setProfileError(e.message);
    } finally {
      setProfileBusy(false);
    }
  };

  const selectQueueItem = (row) => {
    const parts = shareParts(row);
    setSelectedPostId(null);
    setSelected(row);
    setDraftTitle(parts ? parts.title : "");
    setDraft(parts ? parts.body : draftWords(row));
    setMaterialChoice(undefined);
    setMoreOpen(false);
    if (row.platform) setPlatform(row.platform);
    setError(null);
    setInfo(null);
  };

  const inInbox = view === "opportunities";
  const inbox = useOpportunityInbox(inInbox, (row) => {
    selectQueueItem(row);
    setView("waiting");
    fetchQueue();
  });

  const share = shareParts(selected);
  // The item the draft shares: the picker's, unless a person changed it here.
  // A draft written before the bin existed records none; the bin item whose
  // link is in its words then stands for it.
  const pickedMaterial =
    selected?.source?.material || (selected && !share ? linkedItem(draftWords(selected), bin) : null);
  const material = materialChoice === undefined ? pickedMaterial : materialChoice;
  const shareLink = share ? (materialChoice ? materialChoice.url : share.link) : "";
  // The draft_text that stores what is on screen.
  const composedDraft = () =>
    share
      ? JSON.stringify({ ...JSON.parse(shareDraftText(share, { title: draftTitle, body: draft })), link_url: shareLink })
      : draft;
  // What a save sends besides the text: the item, when a person changed it.
  const materialPatch = () => (materialChoice === undefined ? {} : { material_id: materialChoice?.id || "" });

  // Put another bin item's link in the draft in place of the current one. A
  // link post keeps its link beside the text; a comment has it in the words.
  const changeMaterial = (next) => {
    setMaterialChoice(next);
    if (share) return;
    setDraft((prev) => swapLink(prev, material?.url, next?.url));
  };
  const titleOk = share ? draftTitle.trim().length > 0 && draftTitle.length <= platformLimits().reddit_share.max : null;
  const limit = platformLimits()[platform] || { max: 0, label: platform };
  const charCount = draft.length;
  const wordCount = countWords(draft);
  const urls = useMemo(() => extractUrls(`${draft}\n${shareLink}`), [draft, shareLink]);

  // Pre-flight gates
  const lengthOk = limit.max === 0 ? null : charCount > 0 && charCount <= limit.max;
  const linkOk = urls.length === 0 ? null : urls.every(u => /^https?:\/\/[^\s]+$/.test(u));
  const draftPresent = (share ? draftTitle : draft).trim().length > 0;
  const dirty = selected && (materialChoice !== undefined || platform !== selected.platform ||
    (share ? draftTitle !== share.title || draft !== share.body : draft !== draftWords(selected)));
  const grade = dirty ? null : selected?.grade_score;
  const latest = selected?.status === "drafted" ? queue.find((row) => row.id === selected.id)
    : selected?.status === "approved" ? approved.find((row) => row.id === selected.id) : null;
  const changedElsewhere = latest && selected.revision && latest.revision !== selected.revision;
  const gradeOk = grade == null ? null : grade >= 0.7;
  const editPayload = () => ({
    revision: selected.revision, draft_text: composedDraft(), platform, ...materialPatch(),
  });

  const preflightBlocksApprove = lengthOk === false || titleOk === false || gradeOk === false || !draftPresent;

  const handleApprove = async () => {
    if (!selected || preflightBlocksApprove) return;
    setBusy(true);
    setError(null); setInfo(null);
    try {
      let reviewed = selected;
      if (materialChoice !== undefined) {
        reviewed = await outreachApi.patchDraft(selected.id, editPayload());
        setSelected(reviewed);
      }
      const row = await outreachApi.approveDraft(selected.id, materialChoice !== undefined ? null : composedDraft(), reviewed.revision);
      setInfo(`${t("outreach.info.approved", { id: selected.id })} ${row?.next || ""}`.trim());
      setSelected(null);
      setDraft("");
      await fetchQueue();
      await fetchApproved();
    } catch (e) {
      setError(t("outreach.errors.approve", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null); setInfo(null);
    try {
      await outreachApi.rejectDraft(selected.id);
      setInfo(t("outreach.info.rejected", { id: selected.id }));
      setSelected(null);
      setDraft("");
      await Promise.all([fetchQueue(), fetchApproved(), fetchHistory()]);
    } catch (e) {
      setError(t("outreach.errors.reject", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  // "rejectAll" | "clearHistory" while that confirmation is open.
  const [confirmBulk, setConfirmBulk] = useState(null);

  const [preview, setPreview] = useState(null);
  const openRejection = async () => {
    setBusy(true);
    setError(null);
    try {
      const snapshot = await outreachApi.previewRejection();
      if (snapshot.drafted + snapshot.approved > 0) {
        setPreview(snapshot);
        setConfirmBulk("rejectAll");
      } else {
        await Promise.all([fetchQueue(), fetchApproved()]);
      }
    } catch (e) {
      setError(t("outreach.rejectAllDialog.failed", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const handleRejectAll = async () => {
    setBusy(true);
    setError(null); setInfo(null);
    try {
      const out = await outreachApi.rejectConfirmed(preview.revision);
      setInfo(t("outreach.rejectAllDialog.done", { count: out.rejected }));
      setSelected(null);
      setDraft("");
    } catch (e) {
      setError(t("outreach.rejectAllDialog.failed", { error: e.message }));
    } finally {
      setConfirmBulk(null);
      await Promise.all([fetchQueue(), fetchApproved(), fetchHistory()]);
      setBusy(false);
    }
  };

  const handleClearHistory = async () => {
    setBusy(true);
    setError(null); setInfo(null);
    try {
      const out = await outreachApi.clearHistory();
      const mark = Date.now();
      try {
        window.localStorage.setItem(POSTS_CLEARED_KEY, String(mark));
      } catch {
        // Without storage the posts are hidden until the page is reloaded.
      }
      setPostsClearedAt(mark);
      setInfo(t("outreach.history.cleared", { count: out?.cleared ?? 0 }));
    } catch (e) {
      setError(t("outreach.history.clearFailed", { error: e.message }));
    } finally {
      setConfirmBulk(null);
      await fetchHistory();
      setBusy(false);
    }
  };

  const handleRedraft = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null); setInfo(null);
    const priorId = selected.id;
    try {
      const out = await outreachApi.draftComment({
        platform,
        thread_context: draftWords(selected)
          ? `(prior draft was: "${draftWords(selected)}") — redraft with a different angle.`
          : "",
        target_url: selected.target_url,
        target_thread_id: selected.target_thread_id,
        tone,
        mode: "comment",
      });
      setDraft(out.draft || "");
      setInfo(t("outreach.info.redrafted", { grade: (out.grade ?? 0).toFixed(2), reason: out.reason || "" }));
      try {
        await outreachApi.rejectDraft(priorId);
      } catch (_) {
        /* prior may already be gone */
      }
      await fetchQueue();
      if (out.audit_id) {
        const rows = await outreachApi.fetchQueue();
        const next = (Array.isArray(rows) ? rows : []).find((r) => r.id === out.audit_id);
        if (next) selectQueueItem(next);
      }
    } catch (e) {
      setError(t("outreach.errors.redraft", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const handleRegrade = async () => {
    setBusy(true);
    setError(null);
    setInfo(null);
    try {
      const result = await outreachApi.regradeDraft(selected.id, selected.revision);
      setSelected((current) => current?.revision === selected.revision ? result.draft : current);
      setInfo(result.reason || null);
      await fetchQueue();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEdit = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null); setInfo(null);
    try {
      const updated = await outreachApi.patchDraft(selected.id, editPayload());
      selectQueueItem(updated);
      if (selected.status === "approved" && updated.status === "drafted") setView("waiting");
      setInfo(t("outreach.info.saved", { id: selected.id }));
      await Promise.all([fetchQueue(), fetchApproved()]);
    } catch (e) {
      setError(t("outreach.errors.save", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const handleUnapprove = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null); setInfo(null);
    try {
      const row = await outreachApi.unapproveDraft(selected.id);
      setInfo(t("outreach.info.backToWaiting", { id: selected.id }));
      setView("waiting");
      selectQueueItem(row);
      await Promise.all([fetchQueue(), fetchApproved()]);
    } catch (e) {
      setError(t("outreach.errors.unapprove", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const openNewDraft = () => {
    setNdPlatform(platform || "reddit");
    setNdAction("comment");
    setNdUrl("");
    setNdThreadId("");
    setNdContext("");
    setNdBody("");
    setNdGrade(null);
    setNdSeededId(null);
    setNewDraftOpen(true);
    setError(null); setInfo(null);
  };

  const handleSeedNewDraftLLM = async () => {
    if (!ndContext.trim()) {
      setModalError(t("outreach.errors.needContext"));
      return;
    }
    setNdBusy(true);
    setModalError(null);
    try {
      const out = await outreachApi.draftComment({
        platform: ndPlatform,
        mode: ndAction === "share" ? "share" : "comment",
        thread_context: ndContext,
        target_url: ndUrl || null,
        target_thread_id: ndThreadId || null,
        tone,
        share_target: ndThreadId || ndUrl || "(unspecified)",
        share_link: ndUrl || undefined,
      });
      setNdBody(out.draft || "");
      setNdGrade(out.grade != null ? Number(out.grade) : null);
      // /draft-comment also persisted a row. Remember its id so Save PATCHes
      // it instead of creating a sibling row.
      if (out.audit_id) setNdSeededId(out.audit_id);
      await fetchQueue();
    } catch (e) {
      setModalError(t("outreach.errors.seed", { error: e.message }));
    } finally {
      setNdBusy(false);
    }
  };

  const handleSaveNewDraft = async () => {
    if (!ndBody.trim()) {
      setModalError(t("outreach.errors.emptyBody"));
      return;
    }
    setNdBusy(true);
    setModalError(null); setInfo(null);
    try {
      // If the LLM seeded this draft, /draft-comment already wrote the row —
      // PATCH it. Otherwise POST a fresh row.
      const payload = {
        platform: ndPlatform,
        action: ndAction,
        target_url: ndUrl || null,
        target_thread_id: ndThreadId || null,
        draft_text: ndBody,
        thread_context: ndContext,
        ...(ndSeededId ? {} : { grade_score: ndGrade }),
      };
      const row = ndSeededId
        ? await outreachApi.patchDraft(ndSeededId, payload)
        : await outreachApi.createDraft(payload);
      setNewDraftOpen(false);
      setInfo(
        ndSeededId
          ? t("outreach.info.updatedDraft", { id: row.id })
          : t("outreach.info.createdDraft", { id: row.id }),
      );
      await fetchQueue();
      setView("waiting");
      // Auto-select the freshly saved row so the user can immediately keep
      // editing or hit Approve without hunting for it in the list.
      selectQueueItem(row);
    } catch (e) {
      setModalError(t("outreach.errors.save", { error: e.message }));
    } finally {
      setNdBusy(false);
    }
  };

  // When the pass buttons below start their run: now, in the night shift, or at a time.
  const [passWhen, setPassWhen] = useState({ when: WHEN.NOW });
  const [passAtOpen, setPassAtOpen] = useState(false);

  const handleRunPass = async (passPlatform) => {
    setBusy(true);
    setError(null); setInfo(null);
    try {
      const body = { platform: passPlatform };
      // YouTube: scout keyword_profiles then immediately draft (GitHub CTA).
      if (passPlatform === "youtube") {
        body.chain_draft = true;
      }
      const topicList = passTopics
        .split(/[,;\n]+/)
        .map((t) => t.trim())
        .filter(Boolean);
      if (topicList.length && (passPlatform === "youtube" || passPlatform === "reddit")) {
        body.topics = topicList;
      }
      if (passWhen.when !== WHEN.NOW) {
        body.when = passWhen.when;
        if (passWhen.when === WHEN.AT) body.at = passWhen.at;
        await outreachApi.runPass(body);
        window.dispatchEvent(new Event(NIGHT_SHIFT_CHANGED_EVENT));
        setInfo(
          passWhen.when === WHEN.AT
            ? t("jobs.nightShift.addedAt", { time: new Date(passWhen.at).toLocaleString(uiLocale()) })
            : t("jobs.nightShift.added"),
        );
        return;
      }
      const out = await outreachApi.runPass(body);
      if (out.task_id != null) setLastTaskId(out.task_id);
      setInfo(out.message || t("outreach.info.passQueued", { platform: passPlatform, id: out.task_id }));
      // Pass takes seconds-to-minutes on the worker. Refresh once now and
      // again shortly after so the new draft lands in the visible queue
      // without making the user hit the refresh icon.
      await fetchQueue();
      await fetchApproved();
      clearTimeout(passRefreshRef.current);
      passRefreshRef.current = setTimeout(() => { fetchQueue(); fetchApproved(); fetchStatus(); }, 8000);
    } catch (e) {
      setError(t("outreach.errors.runPass", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const handleScoutUrl = async ({ silent = false } = {}) => {
    const url = (ndUrl || "").trim();
    if (!url || !/^https?:\/\//i.test(url)) {
      if (!silent) setModalError(t("outreach.errors.needUrl"));
      return;
    }
    setNdScouting(true);
    if (!silent) setModalError(null);
    try {
      const out = await outreachApi.scoutUrl(url);
      // The scout returns thread_context already concatenated. If the user
      // hasn't typed anything in Topic, fill it. Otherwise leave their input
      // alone — surface a hint instead.
      if (out.thread_context) {
        setNdContext((prev) => prev && prev.trim() ? prev : out.thread_context);
      }
      if (out.target_thread_id && !ndThreadId) setNdThreadId(out.target_thread_id);
      if (out.suggested_platform) setNdPlatform(out.suggested_platform);
      if (!silent) {
        setInfo(
          t("outreach.info.scouted", {
            host: out.hostname || t("outreach.info.scoutedUrl"),
            source: out.source,
          }),
        );
      }
    } catch (e) {
      if (!silent) setModalError(t("outreach.errors.scout", { error: e.message }));
    } finally {
      setNdScouting(false);
    }
  };

  const handleEnableToggle = () => {
    if (!status) return;
    setKillConfirmOpen(true);
  };

  const confirmEnableToggle = async () => {
    if (!status) return;
    setKillConfirmOpen(false);
    setBusy(true);
    try {
      if (status.enabled) {
        await outreachApi.killOutreach();
      } else {
        await outreachApi.enableOutreach();
      }
      await fetchStatus();
    } catch (e) {
      setError(t("outreach.errors.toggle", { error: e.message }));
    } finally {
      setBusy(false);
    }
  };

  const confirmPostingStopToggle = async () => {
    if (!status) return;
    const stopping = !status.posting_stopped;
    setPostingStopConfirmOpen(false);
    setBusy(true);
    try {
      if (stopping) {
        const result = await outreachApi.stopAllPosting();
        const held = result.held_publishes || 0;
        const inFlight = result.in_flight_publishes || 0;
        setInfo(
          t("outreach.info.postingStopped", { count: held }) +
            (inFlight ? ` ${t("outreach.info.inFlight", { count: inFlight })}` : ""),
        );
      } else {
        await outreachApi.resumePosting();
        setInfo(t("outreach.info.postingResumed"));
      }
      await fetchStatus();
    } catch (e) {
      setError(
        stopping
          ? t("outreach.errors.stop", { error: e.message })
          : t("outreach.errors.resume", { error: e.message }),
      );
    } finally {
      setBusy(false);
    }
  };

  const closeNewDraftModal = async () => {
    if (ndBusy) return;
    if (ndSeededId) {
      try {
        await outreachApi.rejectDraft(ndSeededId);
      } catch (_) {
        /* ignore */
      }
      setNdSeededId(null);
      await fetchQueue();
    }
    setModalError(null);
    setNewDraftOpen(false);
  };

  const handleFetchMeta = async () => {
    if (!citationUrl.trim()) return;
    setCitationLoading(true);
    setCitationMeta(null);
    try {
      setCitationMeta(await outreachApi.fetchMeta(citationUrl.trim()));
    } catch (e) {
      setError(t("outreach.errors.citation", { error: e.message }));
    } finally {
      setCitationLoading(false);
    }
  };

  const insertSnippet = (text) => {
    setDraft((prev) => (prev ? `${prev.trimEnd()}\n\n${text}` : text));
  };

  const insertCitation = () => {
    if (!citationMeta) return;
    const cite = `${citationMeta.title} (${citationMeta.hostname}) — ${citationMeta.url}`;
    insertSnippet(cite);
  };

  // ─────────────────────────────────────────────────────────────────────────
  // Render
  // ─────────────────────────────────────────────────────────────────────────
  // The page is three cards: the drafts, the draft picked from them, and the
  // tools that find posts and hold the setup.
  const cardGroups = [
    { id: "drafts", layout: { x: 0, y: 0, w: 52, h: 100 } },
    { id: "draft", layout: { x: 52, y: 0, w: 78, h: 100 } },
    {
      id: "tools",
      title: t("outreach.cards.tools"),
      layout: { x: 130, y: 0, w: 45, h: 100 },
      tabs: ["find", "materials", "profile", "typing"],
    },
  ];

  const historyRows = history.filter((r) =>
    historyFilter === "all" ? HISTORY_STATUSES.includes(r.status) : r.status === historyFilter);
  const draftRows = view === "waiting" ? queue : view === "queue" ? approved : historyRows;
  const postRows =
    view === "history"
      ? posts.byView.history.filter(
          (r) =>
            new Date(r.created_at).getTime() > postsClearedAt &&
            (historyFilter === "all" || POST_HISTORY_FILTER[r.status] === historyFilter),
        )
      : posts.byView[view] || [];
  // One list, in the order each view reads: the posting queue oldest first, the rest newest first.
  const listRows = [...draftRows, ...postRows.map((record) => ({ post: record, created_at: record.created_at }))].sort(
    (a, b) => (view === "queue" ? 1 : -1) * (a.created_at || "").localeCompare(b.created_at || ""),
  );
  // Saving a queued edit sends it back for approval.
  const queued = selected?.status === "approved";
  const editable = selected?.status === "drafted" || queued;
  const source = selected?.source || null;
  const cadenceLine = status?.cadence
    ? Object.entries(status.cadence)
        .map(([name, c]) =>
          c.redis === "unavailable"
            ? t("outreach.header.redisOffline", { platform: name })
            : t("outreach.header.cadence", { platform: name, posts: c.posts_in_24h ?? 0, cap: c.daily_cap ?? 0 }) +
              (c.last_post_seconds_ago != null ? ` · ${lastPostAgo(t, c.last_post_seconds_ago)}` : ""))
        .join("   ·   ")
    : "";

  const renderPostRow = (record) => (
    <ListItemButton
      key={postKey(record)}
      selected={selectedPostId === record.id}
      onClick={() => { setSelected(null); setSelectedPostId(record.id); }}
      sx={{ borderRadius: 1, mb: 0.5, alignItems: "flex-start" }}
    >
      <ListItemText
        disableTypography
        primary={
          <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", minWidth: 0 }}>
            <Chip size="small" label={posts.specs[record.platform]?.label || record.platform} sx={{ height: 18, fontSize: "0.65rem" }} />
            <Typography variant="caption" noWrap sx={{ color: "text.secondary" }}>
              {t("outreach.queue.postTo", { account: posts.accountName(record) })}
            </Typography>
            {view !== "waiting" && (
              <StatusPill
                label={postStatusLabel(record, posts.specs[record.platform]?.label || record.platform)}
                tone={POST_STATUS_TONE[record.status] || "neutral"}
              />
            )}
            <Box sx={{ flex: 1 }} />
            <Tooltip title={fullDateTime(record.created_at)}>
              <Typography variant="caption" noWrap sx={{ fontWeight: 600, flexShrink: 0 }}>
                {relativeAge(record.created_at)}
              </Typography>
            </Tooltip>
          </Stack>
        }
        secondary={
          <Typography
            variant="caption"
            sx={{ color: "text.secondary", mt: 0.25, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}
          >
            {record.title || record.body || t("social.posts.noText")}
          </Typography>
        }
      />
    </ListItemButton>
  );

  const holds = new Map((watched?.waiting || []).map((item) => [item.id, item.post_wait || item.post_refusal]));
  const renderRow = (row) => row.post ? renderPostRow(row.post) : (
    <ListItemButton
      key={row.id}
      selected={selected?.id === row.id}
      onClick={() => selectQueueItem(row)}
      sx={{ borderRadius: 1, mb: 0.5, alignItems: "flex-start" }}
    >
      <ListItemText
        disableTypography
        primary={
          <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", minWidth: 0 }}>
            <Chip size="small" label={row.platform} sx={{ height: 18, fontSize: "0.65rem" }} />
            <Typography variant="caption" sx={{ color: "text.secondary" }}>{row.action}</Typography>
            {view === "history" && (
              <Chip
                size="small"
                label={statusLabels()[row.status] || row.status}
                color={STATUS_COLORS[row.status] || "default"}
                sx={{ height: 18, fontSize: "0.65rem" }}
              />
            )}
            {view !== "history" && row.grade_score != null && (
              <Chip
                size="small"
                label={t("outreach.queue.grade", { grade: row.grade_score.toFixed(2) })}
                color={row.grade_score >= 0.7 ? "success" : "warning"}
                sx={{ height: 18, fontSize: "0.65rem" }}
              />
            )}
            <Box sx={{ flex: 1 }} />
            <Tooltip title={fullDateTime(row.created_at)}>
              <Typography variant="caption" noWrap sx={{ fontWeight: 600, flexShrink: 0 }}>
                {relativeAge(row.created_at)}
              </Typography>
            </Tooltip>
          </Stack>
        }
        secondary={
          <Typography
            variant="caption"
            sx={{ color: "text.secondary", mt: 0.25, display: "-webkit-box", WebkitLineClamp: 2, WebkitBoxOrient: "vertical", overflow: "hidden" }}
          >
            {row.status === "approved" && holds.get(row.id) && (
              <Box component="span" sx={{ color: "warning.main", display: "block" }}>
                {t("approvals.outreach.queueHeld", { reason: holds.get(row.id) })}
              </Box>
            )}
            {(row.status === "posted" && row.posted_text) || draftWords(row) || t("outreach.queue.emptyDraft")}
          </Typography>
        }
      />
    </ListItemButton>
  );

  return (
    <PageLayout title={t("outreach.header.title")}>
      <PagePrimaryAction>
        <Tooltip title={t("outreach.queue.newTooltip")}>
          <Button size="small" variant="contained" startIcon={<AddIcon />} onClick={(e) => setNewAnchor(e.currentTarget)} sx={{ textTransform: "none" }}>
            {t("outreach.queue.new")}
          </Button>
        </Tooltip>
        <Menu anchorEl={newAnchor} open={Boolean(newAnchor)} onClose={() => setNewAnchor(null)}>
          <MenuItem onClick={() => { setNewAnchor(null); openNewDraft(); }}>{t("outreach.queue.newDraft")}</MenuItem>
          <MenuItem onClick={() => { setNewAnchor(null); setComposingPost(true); }}>{t("outreach.queue.newPost")}</MenuItem>
        </Menu>
      </PagePrimaryAction>
      {/* Status bar: the two switches, and how much has gone out. */}
      <Paper sx={{ px: 1.5, py: 1, mb: 1.5 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, flexWrap: "wrap" }}>
          {status ? (
            <Chip
              size="small"
              icon={<PowerSettingsNewIcon />}
              color={status.enabled ? "success" : "default"}
              label={status.enabled ? t("outreach.header.enabled") : t("outreach.header.disabled")}
              onClick={handleEnableToggle}
              variant="filled"
            />
          ) : (
            <CircularProgress size={16} />
          )}
          <Tooltip title={t("outreach.header.howItWorks")}>
            <Typography variant="caption" noWrap sx={{ color: "text.secondary", flex: 1, minWidth: 0 }}>
              {cadenceLine}
            </Typography>
          </Tooltip>
          {lastTaskId != null && (
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              <Trans
                i18nKey="outreach.header.lastPass"
                values={{ id: lastTaskId }}
                components={{ jobLink: <Link component={RouterLink} to="/tasks" underline="hover" /> }}
              />
            </Typography>
          )}
          {status && (
            <Button
              size="small"
              color={status.posting_stopped ? "success" : "error"}
              variant="outlined"
              startIcon={status.posting_stopped ? <PlayArrowIcon /> : <StopCircleIcon />}
              onClick={() => setPostingStopConfirmOpen(true)}
              disabled={busy}
            >
              {status.posting_stopped ? t("outreach.header.resumePosting") : t("outreach.header.stopPosting")}
            </Button>
          )}
          {desktopNotificationsAvailable() && (
            <FormControlLabel
              sx={{ mr: 0 }}
              control={<Switch size="small" checked={notifyEnabled} onChange={(e) => handleToggleNotify(e.target.checked)} />}
              label={<Typography variant="body2">{t("approvals.notifyMe")}</Typography>}
            />
          )}
          <Button size="small" variant="outlined" onClick={() => setAccountsOpen(true)} sx={{ textTransform: "none" }}>
            {t("outreach.header.accounts")}
          </Button>
          <Tooltip title={t("outreach.header.refresh")}>
            <IconButton
              size="small"
              onClick={() => { fetchStatus(); fetchQueue(); fetchApproved(); fetchHistory(); fetchSnippets(); fetchProfile(); posts.reload(); if (inInbox) inbox.refresh(); }}
            >
              <RefreshIcon />
            </IconButton>
          </Tooltip>
        </Box>
        {status?.posting_stopped && (
          <Alert severity="error" icon={<StopCircleIcon />} sx={{ mt: 1 }}>
            {t("outreach.header.postingStoppedAlert")}
          </Alert>
        )}
      </Paper>

      {error && (
        <Alert severity="error" onClose={() => setError(null)} sx={{ mb: 2 }}>{error}</Alert>
      )}
      {info && (
        <Alert severity="info" onClose={() => setInfo(null)} sx={{ mb: 2 }}>{info}</Alert>
      )}

      {busy && <LinearProgress sx={{ mb: 1 }} />}

      <CardWorkspace
        boardKey="outreach"
        version={3}
        cards={groupCards([
          {
            id: "drafts",
            title: t(inInbox ? "outreach.inbox.title" : "outreach.cards.drafts"),
            body: (
              <Box sx={{ p: 1.5, display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}>
                <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", mb: 1, flexWrap: "wrap", rowGap: 0.5 }}>
                  {[
                    ["opportunities", t("outreach.inbox.title")],
                    ["waiting", t("outreach.views.waiting", { count: waitingList.total + posts.byView.waiting.length })],
                    ["queue", t("outreach.views.queue", { count: approvedList.total + posts.byView.queue.length })],
                    ["history", t("outreach.views.history")],
                  ].map(([id, label]) => (
                    <Chip
                      key={id}
                      size="small"
                      label={label}
                      variant={view === id ? "filled" : "outlined"}
                      color={view === id ? "primary" : "default"}
                      onClick={() => setView(id)}
                    />
                  ))}
                  <Box sx={{ flex: 1 }} />
                </Stack>
                {inInbox ? <OpportunityList inbox={inbox} /> : (
                  <>
                    {view === "history" ? (
                      <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", mb: 1, flexWrap: "wrap", rowGap: 0.5 }}>
                        {[...HISTORY_STATUSES, "all"].map((f) => (
                          <Chip
                            key={f}
                            size="small"
                            label={statusLabels()[f] || f}
                            variant={historyFilter === f ? "filled" : "outlined"}
                            onClick={() => setHistoryFilter(f)}
                            sx={{ textTransform: "capitalize", height: 20, fontSize: "0.7rem" }}
                          />
                        ))}
                        <Box sx={{ flex: 1 }} />
                        {(history.some((r) => HISTORY_STATUSES.includes(r.status)) || postRows.length > 0) && (
                          <Tooltip title={t("outreach.history.clearTooltip")}>
                            <span>
                              <Button size="small" disabled={busy} onClick={() => setConfirmBulk("clearHistory")} sx={{ textTransform: "none", py: 0 }}>
                                {t("outreach.history.clear")}
                              </Button>
                            </span>
                          </Tooltip>
                        )}
                      </Stack>
                    ) : (
                      <Stack direction="row" sx={{ alignItems: "center", mb: 1 }}>
                        <Typography variant="caption" sx={{ color: "text.secondary", flex: 1 }}>
                          {view === "waiting" ? t("outreach.views.waitingHelp") : t("outreach.views.queueHelp")}
                        </Typography>
                        {draftCount > 0 && (
                          <Tooltip title={t("outreach.queue.rejectAllTooltip")}>
                            <span>
                              <Button size="small" color="error" disabled={busy} onClick={openRejection} sx={{ textTransform: "none", py: 0, flexShrink: 0 }}>
                                {t("outreach.queue.rejectAll", { count: draftCount })}
                              </Button>
                            </span>
                          </Tooltip>
                        )}
                      </Stack>
                    )}
                    <Box sx={{ flex: 1, minHeight: 0, overflowY: "auto" }}>
                      {(view === "history" ? loadingHistory && history.length === 0 : activeList.loading && activeList.rows.length === 0) ? (
                        <CircularProgress size={20} />
                      ) : listRows.length === 0 ? (
                        <Typography variant="body2" sx={{ color: "text.secondary" }}>
                          {view === "waiting"
                            ? t("outreach.queue.empty")
                            : view === "queue"
                              ? t("outreach.views.queueEmpty")
                              : t("outreach.views.historyEmpty")}
                        </Typography>
                      ) : (
                        <>
                          <List dense disablePadding>{listRows.map(renderRow)}</List>
                          {view !== "history" && activeList.rows.length < activeList.total && (
                            <Button fullWidth disabled={activeList.loading} onClick={activeList.loadMore}>
                              {t("outreach.queue.loadMore")}
                            </Button>
                          )}
                        </>
                      )}
                    </Box>
                  </>
                )}
              </Box>
            ),
          },
          {
            id: "draft",
            title: t(inInbox ? "outreach.inbox.conversation" : "outreach.cards.draft"),
            body: inInbox ? <OpportunityDetail inbox={inbox} /> : selectedPost ? (
              <PostDetail
                key={postKey(selectedPost)}
                record={selectedPost}
                spec={posts.specs[selectedPost.platform] || null}
                connection={posts.connections.find((c) => c.id === selectedPost.connection_id) || null}
                accountLabel={posts.accountName(selectedPost)}
                onChanged={posts.reload}
                onInfo={(message) => { setError(null); setInfo(message); }}
                onError={(message) => setError(message)}
              />
            ) : !selected ? (
              <Box sx={{ p: 3 }}>
                <Typography variant="body2" sx={{ color: "text.secondary" }}>
                  {t("outreach.draft.empty")}
                </Typography>
              </Box>
            ) : (
              <Box sx={{ p: 1.5, display: "flex", flexDirection: "column", gap: 1.25, height: "100%", minHeight: 0, overflowY: "auto" }}>
                <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
                  <Typography variant="subtitle1" sx={{ fontWeight: 600, textTransform: "capitalize" }}>{selected.platform}</Typography>
                  <Chip size="small" variant="outlined" label={selected.action} />
                  <Chip size="small" label={statusLabels()[selected.status] || selected.status} color={STATUS_COLORS[selected.status] || "default"} />
                  {grade != null && (
                    <Chip
                      size="small"
                      variant="outlined"
                      color={grade >= 0.7 ? "success" : "warning"}
                      label={t("outreach.queue.grade", { grade: grade.toFixed(2) })}
                    />
                  )}
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>#{selected.id}</Typography>
                  <Box sx={{ flex: 1 }} />
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>
                    {t("outreach.draft.draftedAgo", { age: relativeAge(selected.created_at) })}
                  </Typography>
                  <Typography variant="caption" sx={{ color: "text.secondary" }}>
                    {fullDateTime(selected.created_at)}
                  </Typography>
                </Stack>
                {changedElsewhere && (
                  <Alert severity="warning" action={
                    <Button color="inherit" onClick={() => selectQueueItem(latest)}>{t("outreach.action.reload")}</Button>
                  }>
                    {t("outreach.queue.changed")}
                  </Alert>
                )}
                {selected.target_url && (
                  <Link href={selected.target_url} target="_blank" rel="noopener" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5, fontSize: "0.85rem", wordBreak: "break-all" }}>
                    {selected.target_url} <OpenInNewIcon fontSize="inherit" />
                  </Link>
                )}
                {source && (source.title || source.text || source.why) && (
                  <Box sx={{ borderLeft: 3, borderColor: "divider", pl: 1 }}>
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>
                      {source.author
                        ? t("approvals.outreach.chat.answeringAuthor", { author: source.author })
                        : t("approvals.outreach.chat.answering")}
                      {source.community ? ` ${t("approvals.outreach.chat.answeringIn", { community: source.community })}` : ""}
                    </Typography>
                    {source.why && <Typography variant="body2">{t("approvals.outreach.chat.pickedBecause", { why: source.why })}</Typography>}
                    {source.title && <Typography variant="subtitle2">{source.title}</Typography>}
                    {source.text && (
                      <Typography variant="body2" sx={{ whiteSpace: "pre-wrap", maxHeight: 120, overflowY: "auto", color: "text.secondary" }}>
                        {source.text}
                      </Typography>
                    )}
                  </Box>
                )}
                {(material || (editable && bin.length > 0)) && (
                  <Stack direction="row" spacing={1} sx={{ alignItems: "center", border: 1, borderColor: "divider", borderRadius: 1, px: 1, py: 0.5 }}>
                    <Box sx={{ flex: 1, minWidth: 0 }}>
                      <Typography variant="caption" sx={{ display: "block", fontWeight: 600 }}>
                        {material ? t("outreach.materials.picked", { title: material.title }) : t("outreach.materials.sharesNothing")}
                      </Typography>
                      {material && materialChoice === undefined && material.why && (
                        <Typography variant="caption" sx={{ color: "text.secondary" }}>{material.why}</Typography>
                      )}
                      {materialChoice !== undefined && (
                        <Typography variant="caption" sx={{ color: "warning.main" }}>{t("outreach.materials.changedUnsaved")}</Typography>
                      )}
                    </Box>
                    {editable && bin.length > 0 && (
                      <FormControl size="small" sx={{ minWidth: 190, flexShrink: 0 }}>
                        <InputLabel>{t("outreach.materials.change")}</InputLabel>
                        <Select
                          value={material?.id || ""}
                          label={t("outreach.materials.change")}
                          onChange={(e) => changeMaterial(bin.find((item) => item.id === e.target.value) || null)}
                        >
                          {!share && <MenuItem value="">{t("outreach.materials.noLink")}</MenuItem>}
                          {bin
                            .filter((item) => item.enabled && item.use.includes(share ? "share" : "comment"))
                            .map((item) => (
                              <MenuItem key={item.id} value={item.id}>{item.title}</MenuItem>
                            ))}
                        </Select>
                      </FormControl>
                    )}
                  </Stack>
                )}
                <OutreachDraftImage draft={selected} />
                {selected.abort_reason && selected.status !== "drafted" && (
                  <Alert severity="warning" sx={{ py: 0.5 }}>{selected.abort_reason}</Alert>
                )}

                {editable ? (
                  <>
                    {share && (
                      <TextField
                        size="small"
                        fullWidth
                        label={t("social.postFields.title")}
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        helperText={`${draftTitle.length} / ${platformLimits().reddit_share.max}`}
                        error={titleOk === false}
                      />
                    )}
                    <TextField
                      fullWidth
                      multiline
                      minRows={share ? 6 : 9}
                      maxRows={22}
                      label={share ? t("social.postFields.text") : t("approvals.outreach.textLabel")}
                      value={draft}
                      onChange={(e) => setDraft(e.target.value)}
                      placeholder={t("outreach.drafting.placeholder")}
                      sx={{ "& .MuiInputBase-input": { fontSize: "0.95rem" } }}
                    />
                    {shareLink && (
                      <Typography variant="caption" sx={{ color: "text.secondary", wordBreak: "break-all" }}>
                        {t("social.postFields.link")}: {shareLink}
                      </Typography>
                    )}
                    <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 0.5 }}>
                      {[
                        [lengthOk, `${t("outreach.drafting.chars", { count: charCount })}${limit.max > 0 ? ` / ${limit.max}` : ""}`],
                        [linkOk, t("outreach.drafting.linkCount", { count: urls.length })],
                        [gradeOk, t(grade == null ? "outreach.preflight.ungraded" : "outreach.preflight.gradeOk")],
                      ].map(([passed, label]) => (
                        <Stack key={label} direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                          {formatGate(passed)}
                          <Typography variant="caption" sx={{ color: passed === false ? "warning.main" : "text.secondary" }}>{label}</Typography>
                        </Stack>
                      ))}
                      <Typography variant="caption" sx={{ color: "text.secondary" }}>
                        {t("outreach.drafting.words", { count: wordCount })}
                      </Typography>
                    </Stack>
                    <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
                      {!queued && (
                        <Button variant="contained" startIcon={<SendIcon />} disabled={preflightBlocksApprove || changedElsewhere || busy} onClick={handleApprove}>
                          {t("outreach.action.approve")}
                        </Button>
                      )}
                      <Button
                        variant={queued ? "contained" : "outlined"}
                        startIcon={<SaveIcon />}
                        disabled={!draftPresent || busy || Boolean(changedElsewhere) || (queued && !dirty)}
                        onClick={handleSaveEdit}
                      >
                        {t(queued ? "outreach.action.saveForReview" : "outreach.action.saveEdits")}
                      </Button>
                      {!queued && selected.revision && ["comment", "reply"].includes(selected.action) && (source?.title || source?.text) && (
                        <Button variant="outlined" disabled={busy || dirty || !draftPresent || Boolean(changedElsewhere)} onClick={handleRegrade}>
                          {t("outreach.action.regrade")}
                        </Button>
                      )}
                      {queued && (
                        <Button variant="outlined" disabled={busy} onClick={handleUnapprove}>
                          {t("outreach.action.backToWaiting")}
                        </Button>
                      )}
                      <Button color="error" startIcon={<CloseIcon />} disabled={busy} onClick={handleReject}>
                        {t("outreach.action.reject")}
                      </Button>
                      <Box sx={{ flex: 1 }} />
                      <Button size="small" onClick={(e) => setInsertAnchor(e.currentTarget)} sx={{ textTransform: "none" }}>
                        {t("outreach.draft.insert")}
                      </Button>
                      <Button size="small" onClick={() => setMoreOpen((open) => !open)} sx={{ textTransform: "none" }}>
                        {t("outreach.draft.rewrite")}
                      </Button>
                    </Stack>
                    {preflightBlocksApprove && (
                      <Typography variant="caption" sx={{ color: "warning.main" }}>
                        {t("outreach.action.fixWarnings")}
                      </Typography>
                    )}
                    {queued && (
                      <>
                        <Typography variant="caption" sx={{ color: "text.secondary" }}>
                          {t("outreach.queue.approvedEditNote")}
                        </Typography>
                        <QueuedDraftState
                          draft={selected}
                          disabled={busy || dirty}
                          onInfo={(message) => { setError(null); setInfo(message); }}
                          onError={(message) => setError(message)}
                        />
                      </>
                    )}
                    {moreOpen && (
                      <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", rowGap: 1 }}>
                        <FormControl size="small" sx={{ minWidth: 180 }}>
                          <InputLabel>{t("outreach.drafting.platform")}</InputLabel>
                          <Select value={platform} disabled={queued} label={t("outreach.drafting.platform")} onChange={(e) => setPlatform(e.target.value)}>
                            {platformOptions().map((p) => (<MenuItem key={p.value} value={p.value}>{p.label}</MenuItem>))}
                          </Select>
                        </FormControl>
                        <FormControl size="small" sx={{ minWidth: 220 }}>
                          <InputLabel>{t("outreach.drafting.tone")}</InputLabel>
                          <Select value={tone} label={t("outreach.drafting.tone")} onChange={(e) => setTone(e.target.value)}>
                            {toneOptions().map((option) => (
                              <MenuItem key={option.value} value={option.value}>{option.label}</MenuItem>
                            ))}
                          </Select>
                        </FormControl>
                        <Tooltip title={t("outreach.drafting.redraftTooltip")}>
                          <span>
                            <Button size="small" variant="outlined" startIcon={<AddCommentIcon />} onClick={handleRedraft} disabled={busy}>
                              {t("outreach.drafting.redraft")}
                            </Button>
                          </span>
                        </Tooltip>
                      </Stack>
                    )}
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>
                      {t("outreach.action.note")}
                    </Typography>
                    <Popover
                      open={Boolean(insertAnchor)}
                      anchorEl={insertAnchor}
                      onClose={() => setInsertAnchor(null)}
                      anchorOrigin={{ vertical: "top", horizontal: "right" }}
                      transformOrigin={{ vertical: "bottom", horizontal: "right" }}
                    >
                      <Box sx={{ p: 1.5, width: 340, maxHeight: 420, overflowY: "auto" }}>
                        <Typography variant="subtitle2" sx={{ mb: 1 }}>{t("outreach.snippets.title")}</Typography>
            {loadingSnippets ? (
              <CircularProgress size={20} />
            ) : snippets && (snippets.pitch || snippets.site_url || snippets.repo_url || snippets.videos?.length || Object.keys(snippets.feature_blurbs || {}).length) ? (
              <Stack spacing={0.5}>
                {snippets.pitch && (
                  <Button size="small" variant="outlined" onClick={() => insertSnippet(snippets.pitch)}>
                    {t("outreach.snippets.insertPitch")}
                  </Button>
                )}
                {snippets.site_url && (
                  <Button size="small" variant="outlined" onClick={() => insertSnippet(snippets.site_url)}>
                    {t("outreach.snippets.insertSiteUrl")}
                  </Button>
                )}
                {snippets.repo_url && (
                  <Button size="small" variant="outlined" onClick={() => insertSnippet(snippets.repo_url)}>
                    {t("outreach.snippets.insertRepoUrl")}
                  </Button>
                )}
                {(snippets.videos || []).map((v, i) => (
                  <Button key={`${v.url}-${i}`} size="small" variant="outlined" onClick={() => insertSnippet(v.url)}>
                    {t("outreach.snippets.insertVideo", {
                      label: v.label || t("outreach.snippets.videoNumber", { number: i + 1 }),
                    })}
                  </Button>
                ))}
                {Object.keys(snippets.feature_blurbs || {}).length > 0 && (
                  <>
                    <Divider sx={{ my: 1 }} />
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("outreach.snippets.featureBlurbs")}</Typography>
                    {Object.entries(snippets.feature_blurbs).map(([k, v]) => (
                      <Tooltip key={k} title={v} placement="left">
                        <Button size="small" sx={{ justifyContent: "flex-start", textTransform: "none" }} onClick={() => insertSnippet(v)}>
                          {k}
                        </Button>
                      </Tooltip>
                    ))}
                  </>
                )}
              </Stack>
            ) : snippets ? (
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t("outreach.snippets.fillProfile")}
              </Typography>
            ) : (
              <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("outreach.snippets.unavailable")}</Typography>
            )}
                        <Divider sx={{ my: 1.5 }} />
                        <Typography variant="subtitle2" sx={{ mb: 1 }}>{t("outreach.citation.title")}</Typography>
            <Stack direction="row" spacing={1} sx={{ mb: 1 }}>
              <TextField
                size="small"
                fullWidth
                placeholder={t("outreach.citation.placeholder")}
                value={citationUrl}
                onChange={(e) => setCitationUrl(e.target.value)}
              />
              <Button
                size="small"
                variant="contained"
                onClick={handleFetchMeta}
                disabled={!citationUrl.trim() || citationLoading}
              >
                {citationLoading ? <CircularProgress size={16} /> : t("outreach.citation.fetch")}
              </Button>
            </Stack>
            {citationMeta && (
              <Stack spacing={0.5}>
                <Typography variant="body2"><strong>{citationMeta.title || t("outreach.citation.noTitle")}</strong></Typography>
                <Typography variant="caption" sx={{ color: "text.secondary" }}>{citationMeta.hostname}</Typography>
                {citationMeta.description && (
                  <Typography variant="caption" sx={{ fontStyle: "italic" }}>{citationMeta.description}</Typography>
                )}
                <Box>
                  <Button size="small" onClick={insertCitation}>{t("outreach.citation.insert")}</Button>
                </Box>
              </Stack>
            )}
                      </Box>
                    </Popover>
                  </>
                ) : (
                  <>
                    <Paper variant="outlined" sx={{ p: 1.5, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                      <Typography variant="body2">
                        {(selected.status === "posted" && selected.posted_text) || draftWords(selected) || t("outreach.queue.emptyDraft")}
                      </Typography>
                      {share?.link && (
                        <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 1, wordBreak: "break-all" }}>
                          {t("social.postFields.link")}: {share.link}
                        </Typography>
                      )}
                    </Paper>
                  </>
                )}
              </Box>
            ),
          },
          {
            id: "find",
            title: t("outreach.tabs.find"),
            body: (
              <Box sx={{ p: 1.5 }}>
                <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 1 }}>
                  {t("outreach.find.help")}
                </Typography>
            <Stack direction="row" spacing={0.5} sx={{ mb: 1, flexWrap: "wrap" }}>
              <Tooltip title={t("outreach.queue.redditPassTooltip")}>
                <span style={{ flex: 1, minWidth: "30%" }}>
                  <Button
                    fullWidth
                    size="small"
                    variant="text"
                    startIcon={<PlayArrowIcon />}
                    disabled={busy || !status?.enabled || status?.posting_stopped}
                    onClick={() => handleRunPass("reddit")}
                    sx={{ textTransform: "none", justifyContent: "flex-start", fontSize: "0.75rem" }}
                  >
                    {t("outreach.queue.redditPass")}
                  </Button>
                </span>
              </Tooltip>
              <Tooltip title={t("outreach.queue.youtubePassTooltip")}>
                <span style={{ flex: 1, minWidth: "30%" }}>
                  <Button
                    fullWidth
                    size="small"
                    variant="text"
                    startIcon={<PlayArrowIcon />}
                    disabled={busy || !status?.enabled || status?.posting_stopped}
                    onClick={() => handleRunPass("youtube")}
                    sx={{ textTransform: "none", justifyContent: "flex-start", fontSize: "0.75rem" }}
                  >
                    {t("outreach.queue.youtubePass")}
                  </Button>
                </span>
              </Tooltip>
              <Tooltip title={t("outreach.queue.selfShareTooltip")}>
                <span style={{ flex: 1, minWidth: "30%" }}>
                  <Button
                    fullWidth
                    size="small"
                    variant="text"
                    startIcon={<PlayArrowIcon />}
                    disabled={busy || !status?.enabled || status?.posting_stopped}
                    onClick={() => handleRunPass("self_share")}
                    sx={{ textTransform: "none", justifyContent: "flex-start", fontSize: "0.75rem" }}
                  >
                    {t("outreach.queue.selfShare")}
                  </Button>
                </span>
              </Tooltip>
            </Stack>
            <Box sx={{ mb: 1 }} data-testid="outreach-pass-when">
              <ChoiceChips
                ariaLabel={t("jobs.nightShift.whenLabel")}
                options={[
                  { value: WHEN.NOW, label: t("jobs.nightShift.whenNow") },
                  { value: WHEN.NIGHT_SHIFT, label: t("jobs.nightShift.when.night") },
                  {
                    value: WHEN.AT,
                    label: passWhen.when === WHEN.AT ? new Date(passWhen.at).toLocaleString(uiLocale()) : t("jobs.nightShift.atMenu"),
                  },
                ]}
                value={passWhen.when}
                onChange={(next) => (next === WHEN.AT ? setPassAtOpen(true) : setPassWhen({ when: next }))}
              />
              <AtTimeDialog
                open={passAtOpen}
                onClose={() => setPassAtOpen(false)}
                onPick={(at) => {
                  setPassAtOpen(false);
                  setPassWhen({ when: WHEN.AT, at });
                }}
              />
            </Box>
            <TextField
              size="small"
              fullWidth
              label={t("outreach.queue.passTopics")}
              placeholder={t("outreach.queue.passTopicsPlaceholder")}
              value={passTopics}
              onChange={(e) => setPassTopics(e.target.value)}
              helperText={t("outreach.queue.passTopicsHelp")}
              sx={{ mb: 1, "& .MuiFormHelperText-root": { fontSize: "0.65rem", mx: 0 } }}
              slotProps={{
                htmlInput: { "aria-label": t("outreach.queue.passTopicsLabel") }
              }}
            />
            <Typography
              variant="caption"
              sx={{ color: "text.secondary", display: "block", mb: 1, fontSize: "0.65rem" }}
            >
              {t("outreach.queue.youtubePassNote")}
            </Typography>
            <Paper variant="outlined" sx={{ mb: 1, p: 1 }}>
              <Typography variant="caption" sx={{ fontWeight: 600, display: "block", mb: 0.5 }}>
                {t("outreach.queue.askInChat")}
              </Typography>
              <Stack spacing={0.25}>
                {CHAT_EXAMPLES.map((ex) => (
                  <Typography
                    key={ex}
                    variant="caption"
                    sx={{ color: "text.secondary", fontFamily: "monospace", fontSize: "0.65rem" }}
                  >
                    {ex}
                  </Typography>
                ))}
              </Stack>
            </Paper>
              </Box>
            ),
          },
          {
            id: "materials",
            title: t("outreach.materials.tab"),
            body: <MaterialsCard onChanged={fetchBin} />,
          },
          {
            id: "profile",
            title: t("outreach.profile.title"),
            body: (
              <Box sx={{ p: 1.5 }}>
            <Stack direction="row" sx={{ alignItems: "center", mb: 1 }}>
              <Box sx={{ flex: 1 }} />
              {profile && (
                <Button
                  size="small"
                  variant={profileConfigured ? "text" : "outlined"}
                  startIcon={profileConfigured ? <EditIcon /> : <AddIcon />}
                  onClick={openProfileDialog}
                  sx={{ textTransform: "none", py: 0.25 }}
                >
                  {profileConfigured ? t("outreach.profile.edit") : t("outreach.profile.setUp")}
                </Button>
              )}
            </Stack>
            {!profile ? (
              <CircularProgress size={20} />
            ) : profileConfigured ? (
              <Stack spacing={0.5}>
                <Typography variant="body2" sx={{ fontWeight: 600 }}>{profile.name}</Typography>
                <Typography
                  variant="caption"
                  sx={{ color: "text.secondary", display: "-webkit-box", WebkitLineClamp: 3, WebkitBoxOrient: "vertical", overflow: "hidden" }}
                >
                  {profile.pitch}
                </Typography>
                <Stack direction="row" spacing={0.5} sx={{ flexWrap: "wrap", gap: 0.5 }}>
                  {profile.site_url && (
                    <Chip
                      size="small"
                      variant="outlined"
                      label={t("outreach.profile.site")}
                      sx={{ height: 18, fontSize: "0.65rem" }}
                    />
                  )}
                  {profile.repo_url && (
                    <Chip
                      size="small"
                      variant="outlined"
                      label={t("outreach.profile.repo")}
                      sx={{ height: 18, fontSize: "0.65rem" }}
                    />
                  )}
                  {profile.account_handle && <Chip size="small" variant="outlined" label={`@${profile.account_handle}`} sx={{ height: 18, fontSize: "0.65rem" }} />}
                  <Chip
                    size="small"
                    variant="outlined"
                    label={t("outreach.profile.videoCount", { count: profile.videos?.length || 0 })}
                    sx={{ height: 18, fontSize: "0.65rem" }}
                  />
                  <Chip
                    size="small"
                    variant="outlined"
                    label={t("outreach.profile.featureCount", { count: profile.features?.length || 0 })}
                    sx={{ height: 18, fontSize: "0.65rem" }}
                  />
                </Stack>
                {!profile.site_url && (
                  <Typography variant="caption" sx={{ color: "warning.main" }}>
                    {t("outreach.profile.noSiteUrl")}
                  </Typography>
                )}
              </Stack>
            ) : (
              <Typography variant="body2" sx={{ color: "text.secondary" }}>
                {t("outreach.profile.empty")}
              </Typography>
            )}
              </Box>
            ),
          },
          {
            id: "typing",
            title: t("outreach.typing.title"),
            body: (
              <Box sx={{ p: 0.5, "& > .MuiPaper-root": { mt: 0, boxShadow: "none", backgroundColor: "transparent", backgroundImage: "none" } }}>
                <TypingRhythmCard />
              </Box>
            ),
          },
        ], cardGroups)}
      />

      {/* ── New Draft modal ─────────────────────────────────────────── */}
      <Dialog
        open={newDraftOpen}
        onClose={() => { closeNewDraftModal(); }}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle sx={{ pb: 1 }}>
          {t("outreach.newDraft.title")}
          <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
            {t("outreach.newDraft.subtitle")}
          </Typography>
        </DialogTitle>
        <DialogContent dividers>
          {modalError && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setModalError(null)}>
              {modalError}
            </Alert>
          )}
          <Box sx={{
            display: "grid",
            gridTemplateColumns: { xs: "minmax(0, 1fr)", md: "260px minmax(0, 1fr)" },
            gap: 2,
          }}>
            {/* Metadata column */}
            <Stack spacing={1.5}>
              <FormControl size="small" fullWidth>
                <InputLabel>{t("outreach.newDraft.platform")}</InputLabel>
                <Select value={ndPlatform} label={t("outreach.newDraft.platform")} onChange={(e) => setNdPlatform(e.target.value)}>
                  {platformOptions().map(p => (
                    <MenuItem key={p.value} value={p.value}>
                      {p.label}{p.posts ? "" : ` ${t("outreach.newDraft.notPosted")}`}
                    </MenuItem>
                  ))}
                </Select>
              </FormControl>
              <FormControl size="small" fullWidth>
                <InputLabel>{t("outreach.newDraft.action")}</InputLabel>
                <Select value={ndAction} label={t("outreach.newDraft.action")} onChange={(e) => setNdAction(e.target.value)}>
                  <MenuItem value="comment">{t("outreach.newDraft.actionComment")}</MenuItem>
                  <MenuItem value="share">{t("outreach.newDraft.actionShare")}</MenuItem>
                </Select>
              </FormControl>
              <Stack direction="row" spacing={0.5} sx={{ alignItems: "flex-start" }}>
                <TextField
                  size="small"
                  label={t("outreach.newDraft.targetUrl")}
                  placeholder="https://reddit.com/r/SideProject/..."
                  value={ndUrl}
                  onChange={(e) => setNdUrl(e.target.value)}
                  // Auto-scout the moment the user tabs/clicks away — only if
                  // they haven't typed a topic yet. Silent so it doesn't fight
                  // the "Save" workflow if the URL is already known-good.
                  onBlur={() => {
                    if (ndUrl.trim() && !ndContext.trim()) {
                      handleScoutUrl({ silent: true });
                    }
                  }}
                  fullWidth
                />
                <Tooltip title={t("outreach.newDraft.scoutTooltip")}>
                  <span>
                    <IconButton
                      size="small"
                      onClick={() => handleScoutUrl()}
                      disabled={ndScouting || !ndUrl.trim()}
                      sx={{ mt: 0.25 }}
                    >
                      {ndScouting ? <CircularProgress size={16} /> : <TravelExploreIcon fontSize="small" />}
                    </IconButton>
                  </span>
                </Tooltip>
              </Stack>
              <TextField
                size="small"
                label={t("outreach.newDraft.threadId")}
                placeholder={t("outreach.newDraft.threadIdPlaceholder")}
                value={ndThreadId}
                onChange={(e) => setNdThreadId(e.target.value)}
                fullWidth
              />
              {!platformOptions().find(p => p.value === ndPlatform)?.posts && (
                <Alert severity="info" sx={{ py: 0.5, fontSize: "0.7rem" }}>
                  {t("outreach.newDraft.notShipped", { platform: ndPlatform })}
                </Alert>
              )}
              <Divider sx={{ my: 0.5 }} />
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t("outreach.newDraft.toneNote", { tone })}
              </Typography>
              {ndGrade != null && (
                <Chip
                  size="small"
                  label={t("outreach.newDraft.grade", { grade: ndGrade.toFixed(2) })}
                  color={ndGrade >= 0.7 ? "success" : "warning"}
                  sx={{ alignSelf: "flex-start" }}
                />
              )}
              {ndSeededId && (
                <Typography variant="caption" sx={{ color: "text.secondary" }}>
                  {t("outreach.newDraft.seeded", { id: ndSeededId })}
                </Typography>
              )}
            </Stack>

            {/* Body column */}
            <Stack spacing={1.5}>
              <TextField
                label={t("outreach.newDraft.context")}
                placeholder={t("outreach.newDraft.contextPlaceholder")}
                value={ndContext}
                onChange={(e) => setNdContext(e.target.value)}
                multiline
                minRows={3}
                maxRows={6}
                fullWidth
              />
              <Stack direction="row" spacing={1}>
                <Tooltip title={t("outreach.newDraft.draftTooltip")}>
                  <span>
                    <Button
                      size="small"
                      variant="outlined"
                      startIcon={ndBusy ? <CircularProgress size={14} /> : <AutoAwesomeIcon />}
                      disabled={ndBusy || !ndContext.trim()}
                      onClick={handleSeedNewDraftLLM}
                    >
                      {t("outreach.newDraft.draftWithLlm")}
                    </Button>
                  </span>
                </Tooltip>
                <Box sx={{ flex: 1 }} />
                <Typography variant="caption" sx={{ color: "text.secondary", alignSelf: "center" }}>
                  {t("outreach.newDraft.chars", { count: ndBody.length })}
                </Typography>
              </Stack>
              <TextField
                label={t("outreach.newDraft.body")}
                placeholder={t("outreach.newDraft.bodyPlaceholder")}
                value={ndBody}
                onChange={(e) => { setNdBody(e.target.value); setNdGrade(null); }}
                multiline
                minRows={10}
                maxRows={20}
                fullWidth
              />
            </Stack>
          </Box>
        </DialogContent>
        <DialogActions>
          <Button onClick={closeNewDraftModal} disabled={ndBusy}>
            {t("outreach.newDraft.cancel")}
          </Button>
          <Button
            variant="contained"
            startIcon={<SaveIcon />}
            onClick={handleSaveNewDraft}
            disabled={ndBusy || !ndBody.trim()}
          >
            {ndSeededId ? t("outreach.newDraft.saveSeeded") : t("outreach.newDraft.save")}
          </Button>
        </DialogActions>
      </Dialog>

      {/* ── What you promote ────────────────────────────────────────── */}
      <Dialog
        open={profileOpen}
        onClose={() => { if (!profileBusy) setProfileOpen(false); }}
        maxWidth="md"
        fullWidth
      >
        <DialogTitle sx={{ pb: 1 }}>
          {t("outreach.profileDialog.title")}
          <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mt: 0.5 }}>
            {t("outreach.profileDialog.subtitle")}
          </Typography>
        </DialogTitle>
        <DialogContent dividers>
          {profileError && (
            <Alert severity="error" sx={{ mb: 2 }} onClose={() => setProfileError(null)}>
              {profileError}
            </Alert>
          )}
          <Stack spacing={1.5}>
            <Stack direction={{ xs: "column", md: "row" }} spacing={1.5}>
              <TextField
                size="small"
                label={t("outreach.profileDialog.name")}
                placeholder={t("outreach.profileDialog.namePlaceholder")}
                value={profileForm.name}
                onChange={(e) => setProfileField("name", e.target.value)}
                fullWidth
                slotProps={{
                  htmlInput: { maxLength: 80 }
                }}
              />
              <TextField
                size="small"
                label={t("outreach.profileDialog.handle")}
                placeholder={t("outreach.profileDialog.handlePlaceholder")}
                value={profileForm.account_handle}
                onChange={(e) => setProfileField("account_handle", e.target.value)}
                fullWidth
                slotProps={{
                  htmlInput: { maxLength: 80 }
                }}
              />
            </Stack>
            <TextField
              size="small"
              label={t("outreach.profileDialog.pitch")}
              placeholder={t("outreach.profileDialog.pitchPlaceholder")}
              value={profileForm.pitch}
              onChange={(e) => setProfileField("pitch", e.target.value)}
              multiline
              minRows={2}
              maxRows={6}
              fullWidth
              slotProps={{
                htmlInput: { maxLength: 2000 }
              }}
            />
            <Stack direction={{ xs: "column", md: "row" }} spacing={1.5}>
              <TextField
                size="small"
                label={t("outreach.profileDialog.siteUrl")}
                placeholder="https://"
                value={profileForm.site_url}
                onChange={(e) => setProfileField("site_url", e.target.value)}
                fullWidth
                helperText={t("outreach.profileDialog.siteUrlHelp")}
              />
              <TextField
                size="small"
                label={t("outreach.profileDialog.repoUrl")}
                placeholder="https://"
                value={profileForm.repo_url}
                onChange={(e) => setProfileField("repo_url", e.target.value)}
                fullWidth
                helperText={t("outreach.profileDialog.repoUrlHelp")}
              />
            </Stack>

            <Divider />
            <Stack direction="row" sx={{ alignItems: "center" }}>
              <Typography variant="subtitle2" sx={{ flex: 1 }}>{t("outreach.profileDialog.videos")}</Typography>
              <Button
                size="small"
                startIcon={<AddIcon />}
                disabled={profileForm.videos.length >= 20}
                onClick={() => addProfileRow("videos", { label: "", url: "" })}
                sx={{ textTransform: "none" }}
              >
                {t("outreach.profileDialog.addVideo")}
              </Button>
            </Stack>
            {profileForm.videos.length === 0 && (
              <Typography variant="caption" sx={{ color: "text.secondary" }}>
                {t("outreach.profileDialog.videosEmpty")}
              </Typography>
            )}
            {profileForm.videos.map((v, i) => (
              <Stack key={`video-${i}`} direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
                <TextField
                  size="small"
                  label={t("outreach.profileDialog.label")}
                  value={v.label}
                  onChange={(e) => setProfileRow("videos", i, "label", e.target.value)}
                  sx={{ width: { xs: "40%", md: 220 } }}
                  slotProps={{
                    htmlInput: { maxLength: 80 }
                  }}
                />
                <TextField
                  size="small"
                  label={t("outreach.profileDialog.url")}
                  placeholder="https://"
                  value={v.url}
                  onChange={(e) => setProfileRow("videos", i, "url", e.target.value)}
                  fullWidth
                />
                <Tooltip title={t("outreach.profileDialog.remove")}>
                  <IconButton size="small" onClick={() => removeProfileRow("videos", i)} sx={{ mt: 0.25 }}>
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Stack>
            ))}

            <Divider />
            <Stack direction="row" sx={{ alignItems: "center" }}>
              <Typography variant="subtitle2" sx={{ flex: 1 }}>{t("outreach.profileDialog.features")}</Typography>
              <Button
                size="small"
                startIcon={<AddIcon />}
                disabled={profileForm.features.length >= 40}
                onClick={() => addProfileRow("features", { key: "", blurb: "", keywords: "" })}
                sx={{ textTransform: "none" }}
              >
                {t("outreach.profileDialog.addFeature")}
              </Button>
            </Stack>
            <Typography variant="caption" sx={{ color: "text.secondary" }}>
              {t("outreach.profileDialog.featuresNote")}
            </Typography>
            {profileForm.features.map((f, i) => (
              <Stack key={`feature-${i}`} direction="row" spacing={1} sx={{ alignItems: "flex-start" }}>
                <TextField
                  size="small"
                  label={t("outreach.profileDialog.key")}
                  placeholder="local_ai"
                  value={f.key}
                  onChange={(e) => setProfileRow("features", i, "key", e.target.value)}
                  sx={{ width: { xs: "30%", md: 160 } }}
                  slotProps={{
                    htmlInput: { maxLength: 40 }
                  }}
                />
                <TextField
                  size="small"
                  label={t("outreach.profileDialog.blurb")}
                  value={f.blurb}
                  onChange={(e) => setProfileRow("features", i, "blurb", e.target.value)}
                  fullWidth
                  slotProps={{
                    htmlInput: { maxLength: 300 }
                  }}
                />
                <TextField
                  size="small"
                  label={t("outreach.profileDialog.keywords")}
                  placeholder={t("outreach.profileDialog.keywordsPlaceholder")}
                  value={f.keywords}
                  onChange={(e) => setProfileRow("features", i, "keywords", e.target.value)}
                  sx={{ width: { xs: "40%", md: 260 } }}
                />
                <Tooltip title={t("outreach.profileDialog.remove")}>
                  <IconButton size="small" onClick={() => removeProfileRow("features", i)} sx={{ mt: 0.25 }}>
                    <CloseIcon fontSize="small" />
                  </IconButton>
                </Tooltip>
              </Stack>
            ))}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setProfileOpen(false)} disabled={profileBusy}>
            {t("outreach.profileDialog.cancel")}
          </Button>
          <Button
            variant="contained"
            startIcon={profileBusy ? <CircularProgress size={14} /> : <SaveIcon />}
            onClick={handleSaveProfile}
            disabled={profileBusy}
          >
            {t("outreach.profileDialog.save")}
          </Button>
        </DialogActions>
      </Dialog>

      <SocialAccountsDialog open={accountsOpen} onClose={() => setAccountsOpen(false)} />
      <PublishModal
        open={composingPost}
        onClose={() => { setComposingPost(false); posts.reload(); }}
        onFeedback={(feedback) => (feedback.severity === "error" ? setError(feedback.message) : setInfo(feedback.message))}
      />

      <ConfirmActionDialog
        open={confirmBulk === "rejectAll"}
        title={t("outreach.rejectAllDialog.title", { count: (preview?.drafted ?? 0) + (preview?.approved ?? 0) })}
        description={t("outreach.rejectAllDialog.description")}
        facts={[
          { label: t("outreach.rejectAllDialog.waiting"), value: preview?.drafted },
          { label: t("outreach.rejectAllDialog.approved"), value: preview?.approved },
        ]}
        keeps={t("outreach.rejectAllDialog.keeps")}
        confirmLabel={t("outreach.rejectAllDialog.confirm")}
        busy={busy}
        onConfirm={handleRejectAll}
        onClose={() => setConfirmBulk(null)}
      />
      <ConfirmActionDialog
        open={confirmBulk === "clearHistory"}
        title={t("outreach.clearHistoryDialog.title")}
        description={t("outreach.clearHistoryDialog.description")}
        keeps={t("outreach.clearHistoryDialog.keeps")}
        confirmLabel={t("outreach.clearHistoryDialog.confirm")}
        busy={busy}
        onConfirm={handleClearHistory}
        onClose={() => setConfirmBulk(null)}
      />

      <Dialog open={postingStopConfirmOpen} onClose={() => setPostingStopConfirmOpen(false)}>
        <DialogTitle>
          {status?.posting_stopped ? t("outreach.postingDialog.resumeTitle") : t("outreach.postingDialog.stopTitle")}
        </DialogTitle>
        <DialogContent>
          <DialogContentText>
            {status?.posting_stopped
              ? t("outreach.postingDialog.resumeBody")
              : t("outreach.postingDialog.stopBody")}
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setPostingStopConfirmOpen(false)}>{t("outreach.postingDialog.cancel")}</Button>
          <Button
            variant="contained"
            color={status?.posting_stopped ? "success" : "error"}
            onClick={confirmPostingStopToggle}
            autoFocus
          >
            {status?.posting_stopped ? t("outreach.postingDialog.resume") : t("outreach.postingDialog.stop")}
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={killConfirmOpen} onClose={() => setKillConfirmOpen(false)}>
        <DialogTitle>
          {status?.enabled ? t("outreach.enableDialog.disableTitle") : t("outreach.enableDialog.enableTitle")}
        </DialogTitle>
        <DialogContent>
          <DialogContentText>
            {status?.enabled
              ? t("outreach.enableDialog.disableBody")
              : t("outreach.enableDialog.enableBody")}
          </DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setKillConfirmOpen(false)}>{t("outreach.enableDialog.cancel")}</Button>
          <Button
            variant="contained"
            color={status?.enabled ? "warning" : "success"}
            onClick={confirmEnableToggle}
            autoFocus
          >
            {status?.enabled ? t("outreach.enableDialog.disable") : t("outreach.enableDialog.enable")}
          </Button>
        </DialogActions>
      </Dialog>
    </PageLayout>
  );
};

export default OutreachPage;
