// The materials bin: the links and videos outreach may share. The profile's
// site, repo and videos are listed without being entered again; a person adds
// others, says what each one shows and which topics it fits, and switches
// items on or off. The picker reads those notes to choose an item for a
// discussion, so an item without a description is rarely picked.
import React, { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  Stack,
  Switch,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import AddIcon from "@mui/icons-material/Add";
import CloseIcon from "@mui/icons-material/Close";
import { fetchMaterials, fetchMeta, saveMaterials } from "../../api/outreachService";
import InfographicKeepersCard from "./InfographicKeepersCard";
import { useUiTranslation } from "../../i18n";
import { relativeAge } from "../../utils/relativeAge";

const USES = ["comment", "share"];
const EMPTY = { url: "", title: "", description: "", topics: "" };

const MaterialsCard = ({ onChanged }) => {
  const { t } = useUiTranslation();
  const [items, setItems] = useState(null);
  const [dailyCap, setDailyCap] = useState(null);
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const [openId, setOpenId] = useState(null);
  const [adding, setAdding] = useState(null);
  const [fetching, setFetching] = useState(false);

  const load = useCallback(async () => {
    try {
      const out = await fetchMaterials();
      setItems(out?.items || []);
      setDailyCap(out?.daily_cap ?? null);
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Every change is saved at once; the answer is the bin as stored.
  const store = async (next) => {
    setItems(next);
    setSaving(true);
    try {
      await saveMaterials(next.map(({ usage: _usage, ...item }) => item));
      setError(null);
      onChanged?.();
    } catch (e) {
      setError(e.message);
      await load();
    } finally {
      setSaving(false);
    }
  };

  const change = (id, patch) => setItems((prev) => prev.map((item) => (item.id === id ? { ...item, ...patch } : item)));
  const commit = (id, patch = {}) => store(items.map((item) => (item.id === id ? { ...item, ...patch } : item)));
  const topicsOf = (value) => (Array.isArray(value) ? value : String(value || "").split(/[,;\n]+/).map((x) => x.trim()).filter(Boolean));

  const fillFromPage = async () => {
    if (!adding?.url.trim()) return;
    setFetching(true);
    try {
      const meta = await fetchMeta(adding.url.trim());
      setAdding((prev) => ({
        ...prev,
        title: prev.title || meta?.title || "",
        description: prev.description || meta?.description || "",
      }));
    } catch (e) {
      setError(e.message);
    } finally {
      setFetching(false);
    }
  };

  const add = async () => {
    await store([...items, { ...adding, url: adding.url.trim(), topics: topicsOf(adding.topics), use: USES, enabled: true }]);
    setAdding(null);
    await load();
  };

  if (items === null) {
    return <Box sx={{ p: 1.5 }}>{error ? <Alert severity="error">{error}</Alert> : <CircularProgress size={20} />}</Box>;
  }

  return (
    <Box sx={{ p: 1.5 }}>
      <Typography variant="subtitle2" sx={{ mb: 0.5 }}>{t("outreach.materials.linksHeading")}</Typography>
      <Stack direction="row" sx={{ alignItems: "center", mb: 1 }}>
        <Typography variant="caption" sx={{ color: "text.secondary", flex: 1 }}>
          {t("outreach.materials.help")}
        </Typography>
        {saving && <CircularProgress size={14} sx={{ mr: 1 }} />}
        <Button size="small" variant="outlined" startIcon={<AddIcon />} onClick={() => setAdding(EMPTY)} sx={{ textTransform: "none", py: 0.25, flexShrink: 0 }}>
          {t("outreach.materials.add")}
        </Button>
      </Stack>
      {error && <Alert severity="error" onClose={() => setError(null)} sx={{ mb: 1 }}>{error}</Alert>}

      {adding && (
        <Box sx={{ border: 1, borderColor: "divider", borderRadius: 1, p: 1, mb: 1 }}>
          <Stack spacing={1}>
            <Stack direction="row" spacing={1}>
              <TextField size="small" fullWidth label={t("outreach.materials.url")} value={adding.url} onChange={(e) => setAdding({ ...adding, url: e.target.value })} />
              <Tooltip title={t("outreach.materials.fillTooltip")}>
                <span>
                  <Button size="small" onClick={fillFromPage} disabled={fetching || !adding.url.trim()} sx={{ textTransform: "none", flexShrink: 0 }}>
                    {fetching ? <CircularProgress size={14} /> : t("outreach.materials.fill")}
                  </Button>
                </span>
              </Tooltip>
            </Stack>
            <TextField size="small" fullWidth label={t("outreach.materials.title")} value={adding.title} onChange={(e) => setAdding({ ...adding, title: e.target.value })} />
            <TextField size="small" fullWidth multiline minRows={2} label={t("outreach.materials.description")} value={adding.description} onChange={(e) => setAdding({ ...adding, description: e.target.value })} />
            <TextField size="small" fullWidth label={t("outreach.materials.topics")} helperText={t("outreach.materials.topicsHelp")} value={adding.topics} onChange={(e) => setAdding({ ...adding, topics: e.target.value })} />
            <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
              <Button size="small" onClick={() => setAdding(null)} sx={{ textTransform: "none" }}>{t("common.cancel")}</Button>
              <Button size="small" variant="contained" onClick={add} disabled={!/^https?:\/\/\S+$/i.test(adding.url.trim())} sx={{ textTransform: "none" }}>
                {t("outreach.materials.add")}
              </Button>
            </Stack>
          </Stack>
        </Box>
      )}

      {items.length === 0 && !adding && (
        <Typography variant="body2" sx={{ color: "text.secondary" }}>{t("outreach.materials.empty")}</Typography>
      )}

      {items.map((item) => {
        const open = openId === item.id;
        const used = item.usage || {};
        return (
          <Box
            key={item.id}
            data-testid={`material-${item.id}`}
            sx={{ border: 1, borderColor: open ? "primary.main" : "divider", borderRadius: 1, p: 1, mb: 0.75, opacity: item.enabled ? 1 : 0.55 }}
          >
            <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", cursor: "pointer", minWidth: 0 }} onClick={() => setOpenId(open ? null : item.id)}>
              <Chip size="small" label={item.kind} sx={{ height: 18, fontSize: "0.65rem" }} />
              <Typography variant="body2" noWrap sx={{ fontWeight: 600, flex: 1, minWidth: 0 }}>{item.title}</Typography>
              {!item.description && (
                <Tooltip title={t("outreach.materials.needsDescription")}>
                  <Chip size="small" color="warning" variant="outlined" label={t("outreach.materials.noDescription")} sx={{ height: 18, fontSize: "0.65rem" }} />
                </Tooltip>
              )}
              <Switch
                size="small"
                checked={item.enabled}
                onClick={(e) => e.stopPropagation()}
                onChange={(e) => commit(item.id, { enabled: e.target.checked })}
                slotProps={{ input: { "aria-label": t("outreach.materials.enabled", { title: item.title }) } }}
              />
            </Stack>
            <Typography variant="caption" noWrap sx={{ color: "text.secondary", display: "block" }}>
              {item.description || item.url}
            </Typography>
            <Typography variant="caption" sx={{ color: "text.secondary", display: "block", fontSize: "0.65rem" }}>
              {used.total
                ? t("outreach.materials.used", { count: used.total, when: relativeAge(used.last_used) })
                : t("outreach.materials.neverUsed")}
              {dailyCap && used.last_24h >= dailyCap ? ` · ${t("outreach.materials.restingToday")}` : ""}
            </Typography>
            {open && (
              <Stack spacing={1} sx={{ mt: 1 }}>
                <Typography variant="caption" sx={{ wordBreak: "break-all" }}>{item.url}</Typography>
                <TextField
                  size="small"
                  fullWidth
                  multiline
                  minRows={2}
                  label={t("outreach.materials.description")}
                  value={item.description}
                  onChange={(e) => change(item.id, { description: e.target.value })}
                  onBlur={() => commit(item.id)}
                />
                <TextField
                  size="small"
                  fullWidth
                  label={t("outreach.materials.topics")}
                  helperText={t("outreach.materials.topicsHelp")}
                  value={Array.isArray(item.topics) ? item.topics.join(", ") : item.topics}
                  onChange={(e) => change(item.id, { topics: e.target.value })}
                  onBlur={() => commit(item.id, { topics: topicsOf(item.topics) })}
                />
                <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                  <Typography variant="caption" sx={{ color: "text.secondary", mr: 0.5 }}>{t("outreach.materials.useIn")}</Typography>
                  {USES.map((use) => (
                    <Chip
                      key={use}
                      size="small"
                      label={t(`outreach.materials.uses.${use}`)}
                      variant={item.use.includes(use) ? "filled" : "outlined"}
                      color={item.use.includes(use) ? "primary" : "default"}
                      onClick={() => commit(item.id, { use: item.use.includes(use) ? item.use.filter((u) => u !== use) : [...item.use, use] })}
                    />
                  ))}
                  <Box sx={{ flex: 1 }} />
                  {item.from_profile ? (
                    <Typography variant="caption" sx={{ color: "text.secondary" }}>{t("outreach.materials.fromProfile")}</Typography>
                  ) : (
                    <Tooltip title={t("outreach.materials.remove")}>
                      <IconButton size="small" aria-label={t("outreach.materials.remove")} onClick={() => store(items.filter((other) => other.id !== item.id))}>
                        <CloseIcon fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  )}
                </Stack>
              </Stack>
            )}
          </Box>
        );
      })}

      <Typography variant="subtitle2" sx={{ mt: 2, mb: 0.5 }}>{t("outreach.materials.imagesHeading")}</Typography>
      <Typography variant="caption" sx={{ color: "text.secondary", display: "block", mb: 0.5 }}>
        {t("outreach.materials.imagesHelp")}
      </Typography>
      <Box sx={{ mx: -1, "& > .MuiPaper-root": { mt: 0, boxShadow: "none", backgroundColor: "transparent", backgroundImage: "none" } }}>
        <InfographicKeepersCard />
      </Box>
    </Box>
  );
};

export default MaterialsCard;
