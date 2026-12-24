import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert, Box, Button, Chip, Divider, LinearProgress, Link, List, ListItemButton,
  MenuItem, Stack, TextField, Typography,
} from "@mui/material";
import { Link as RouterLink } from "react-router-dom";
import BookmarkIcon from "@mui/icons-material/Bookmark";
import { useUiTranslation } from "../../i18n";
import { relativeAge } from "../../utils/relativeAge";
import { fetchOpportunities, runPass, unmuteCommunity, updateOpportunity } from "../../api/outreachService";

export function useOpportunityInbox(active, onDraft) {
  const [data, setData] = useState({ items: [], muted: [] });
  const [selected, setSelected] = useState(null);
  const [saved, setSaved] = useState(false);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [task, setTask] = useState(null);
  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    const id = ++sequence.current;
    setLoading(true);
    try {
      const result = await fetchOpportunities(task);
      if (sequence.current === id) setData(result);
    } catch (e) {
      if (sequence.current === id) setError(e.message);
    } finally {
      if (sequence.current === id) setLoading(false);
    }
  }, [task]);

  useEffect(() => {
    if (!active) return;
    refresh();
    const timer = setInterval(refresh, task && !data.search?.done ? 5000 : 15000);
    return () => clearInterval(timer);
  }, [active, refresh, task, data.search?.done]);

  const rows = data.items.filter((item) => {
    if (saved && !item.saved) return false;
    const { title, text, author, community } = item.source;
    return [item.platform, item.feature, title, text, author, community].join(" ")
      .toLowerCase().includes(filter.trim().toLowerCase());
  });
  const current = rows.find((item) => item.id === selected) || rows[0];
  // A new, higher-ranked result should not replace the conversation being read.
  useEffect(() => {
    if (current) setSelected(current.id);
  }, [current?.id]);

  const perform = async (operation) => {
    setBusy(true);
    setError("");
    let startedSearch = false;
    try {
      const result = await operation();
      if (result.draft) onDraft(result.draft);
      if (result.task_id) {
        startedSearch = true;
        setTask(result.task_id);
        setData((prior) => ({ ...prior, search: null }));
      }
    } catch (e) {
      setError(e.message);
    } finally {
      if (!startedSearch) await refresh();
      setBusy(false);
    }
  };
  return {
    rows, current, saved, setSaved, filter, setFilter, setSelected, loading, busy, task, search: data.search,
    error, clearError: () => setError(""), muted: data.muted, refresh,
    act: (action) => perform(() => updateOpportunity(current, action)),
    unmute: (entry) => perform(() => unmuteCommunity(entry)),
    discover: (platform, topic) => {
      setSaved(false);
      setFilter("");
      return perform(() => runPass({
        platform, inbox_only: true, chain_draft: false, topics: topic.trim() ? [topic.trim()] : [],
      }));
    },
  };
}

const age = (item) => item.published_at ? relativeAge(new Date(item.published_at * 1000).toISOString()) : null;

export function OpportunityList({ inbox }) {
  const { t } = useUiTranslation();
  const [platform, setPlatform] = useState("recon");
  const [topic, setTopic] = useState("");
  const [showMuted, setShowMuted] = useState(false);
  const { rows, busy, current } = inbox;
  return (
    <Stack spacing={1} sx={{ minHeight: 0, overflowY: "auto" }}>
      <Typography variant="caption">{t("outreach.inbox.help")}</Typography>
      <Stack direction="row" gap={1} flexWrap="wrap">
        <TextField size="small" select label={t("outreach.inbox.platform")} value={platform}
          onChange={(e) => setPlatform(e.target.value)} sx={{ minWidth: 110 }}>
          <MenuItem value="recon">Reddit</MenuItem>
          <MenuItem value="youtube">YouTube</MenuItem>
          <MenuItem value="facebook">Facebook</MenuItem>
        </TextField>
        <TextField size="small" label={t("outreach.inbox.topic")} value={topic}
          onChange={(e) => setTopic(e.target.value)} sx={{ flex: "1 1 125px" }} />
        <Button variant="outlined" disabled={busy} onClick={() => inbox.discover(platform, topic)}>
          {t("outreach.inbox.find")}
        </Button>
      </Stack>
      {inbox.task && (
        <Link component={RouterLink} to="/tasks" variant="caption">
          {t("outreach.inbox.task", { id: inbox.task })}
        </Link>
      )}
      {inbox.search && !inbox.search.done && (
        <LinearProgress variant={inbox.search.progress ? "determinate" : "indeterminate"} value={inbox.search.progress} />
      )}
      {inbox.search?.notes?.length > 0 && (
        <Typography variant="caption" color="text.secondary">{inbox.search.notes.join(" ")}</Typography>
      )}
      <Divider />
      <TextField size="small" label={t("outreach.inbox.filter")} value={inbox.filter}
        onChange={(e) => inbox.setFilter(e.target.value)} />
      <Stack direction="row" gap={1} flexWrap="wrap">
        {[false, true].map((saved) => (
          <Chip key={String(saved)} size="small" color={inbox.saved === saved ? "primary" : "default"}
            label={t(saved ? "outreach.inbox.saved" : "outreach.inbox.all")} onClick={() => inbox.setSaved(saved)} />
        ))}
        {inbox.muted.length > 0 && (
          <Chip size="small" label={t("outreach.inbox.muted", { count: inbox.muted.length })}
            onClick={() => setShowMuted(!showMuted)} />
        )}
      </Stack>
      {showMuted && inbox.muted.map((entry) => (
        <Button key={entry.platform + entry.community} disabled={busy} onClick={() => inbox.unmute(entry)}>
          {t("outreach.inbox.unmute")} · {entry.platform} · {entry.community}
        </Button>
      ))}
      {inbox.error && <Alert severity="error" onClose={inbox.clearError}>{inbox.error}</Alert>}
      {(inbox.loading || busy) && <LinearProgress />}
      {!rows.length && !inbox.loading && (
        <Typography variant="body2" color="text.secondary">
          {t(inbox.saved || inbox.filter ? "outreach.inbox.noMatches" : "outreach.inbox.empty")}
        </Typography>
      )}
      <List dense disablePadding>
        {rows.map((item) => (
          <ListItemButton key={item.id} selected={current?.id === item.id} disabled={busy}
            onClick={() => inbox.setSelected(item.id)} sx={{ gap: 1.25, borderRadius: 1, py: 1.25 }}>
            <Chip size="small" variant="outlined" color={item.blocked ? "warning" : "primary"}
              label={item.blocked ? t("outreach.inbox.held") : item.score + "/100"} />
            <Box sx={{ flex: 1, minWidth: 0 }}>
              <Typography variant="caption" color="text.secondary" component="div" noWrap>
                {[item.platform, item.source.community, age(item)].filter(Boolean).join(" · ")}
              </Typography>
              <Typography variant="body2" sx={{ display: "-webkit-box", WebkitLineClamp: 2,
                WebkitBoxOrient: "vertical", overflow: "hidden", overflowWrap: "anywhere" }}>
                {item.source.title || item.source.text}
              </Typography>
            </Box>
            {item.saved && <BookmarkIcon color="primary" fontSize="small" titleAccess={t("outreach.inbox.saved")} />}
          </ListItemButton>
        ))}
      </List>
    </Stack>
  );
}

export function OpportunityDetail({ inbox }) {
  const { t } = useUiTranslation();
  const { current: item, busy, act } = inbox;
  if (!item) return <Typography color="text.secondary" sx={{ p: 2 }}>{t("outreach.inbox.select")}</Typography>;
  const { source, points } = item;
  return (
    <Stack spacing={1.5} sx={{ p: 2, height: "100%", overflowY: "auto", overflowWrap: "anywhere" }}>
      <Stack direction="row" alignItems="center" flexWrap="wrap" gap={1}>
        <Chip color="primary" label={t("outreach.inbox.score", { score: item.score })} />
        <Typography variant="caption">
          {[item.platform, source.community, source.author, age(item) ||
            t("outreach.inbox.found", { age: relativeAge(item.found_at) })].filter(Boolean).join(" · ")}
        </Typography>
      </Stack>
      {source.title && <Typography variant="h6">{source.title}</Typography>}
      {source.text && <Typography variant="body2" sx={{ whiteSpace: "pre-wrap" }}>{source.text}</Typography>}
      {/^(https?):\/\//i.test(item.target_url) && (
        <Link href={item.target_url} target="_blank" rel="noopener noreferrer">{t("outreach.inbox.open")}</Link>
      )}
      <Divider />
      <Typography variant="subtitle2">{t("outreach.inbox.why")}</Typography>
      <Stack direction="row" flexWrap="wrap" gap={1}>
        <Chip size="small" label={item.checked ? t("outreach.inbox.fit", { n: points.fit }) : t("outreach.inbox.unchecked")} />
        <Chip size="small" label={item.published_at ? t("outreach.inbox.age", { n: points.freshness }) : t("outreach.inbox.unknown")} />
        <Chip size="small" label={t("outreach.inbox.question", { n: points.question })} />
      </Stack>
      {item.feature && <Typography variant="caption">{t("outreach.inbox.feature", { feature: item.feature })}</Typography>}
      {source.why && <Typography variant="body2">{source.why}</Typography>}
      {item.blocked ? <Alert severity="warning">{item.blocked}</Alert> : (
        <Typography variant="body2">{t(item.action === "reply" ? "outreach.inbox.replyTip"
          : points.question ? "outreach.inbox.answerTip" : "outreach.inbox.discussTip")}</Typography>
      )}
      {item.automatic && <Alert severity="info">{t("outreach.inbox.auto")}</Alert>}
      <Stack direction="row" gap={1} flexWrap="wrap">
        <Button variant="contained" disabled={busy || Boolean(item.blocked)} onClick={() => act("draft")}>
          {t("outreach.inbox.draft")}
        </Button>
        <Button variant="outlined" disabled={busy} onClick={() => act(item.saved ? "unsave" : "save")}>
          {t(item.saved ? "outreach.inbox.unsave" : "outreach.inbox.save")}
        </Button>
        <Button disabled={busy} onClick={() => act("dismiss")}>{t("outreach.inbox.dismiss")}</Button>
        {source.community && <Button disabled={busy} onClick={() => act("mute")}>{t("outreach.inbox.mute")}</Button>}
      </Stack>
    </Stack>
  );
}
