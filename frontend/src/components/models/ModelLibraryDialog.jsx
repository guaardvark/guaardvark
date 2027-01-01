// frontend/src/components/models/ModelLibraryDialog.jsx
// Every model Guaardvark can install, in one list (GET /api/settings/model-library):
// what is on this computer, how big it is, Install and Remove. Installs run
// through the shared download store, so progress, the footer and the studios'
// own lists follow them as they do for an install started in a studio.

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import axios from "axios";
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  LinearProgress,
  MenuItem,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import CheckCircleIcon from "@mui/icons-material/CheckCircle";
import CloseIcon from "@mui/icons-material/Close";
import CloudDownloadIcon from "@mui/icons-material/CloudDownload";
import { offerNetworkAccess } from "../../api/networkAccess";
import { translate, useUiTranslation } from "../../i18n";
import { DOWNLOAD_KINDS, downloadModelOf, useModelDownloadsStore } from "../../stores/useModelDownloadsStore";
import { formatUiError } from "../../utils/uiError";
import TrainAdapterInstall from "../filmcrew/TrainAdapterInstall";
import AddImageModelDialog from "../modals/AddImageModelDialog";
import AddVideoModelDialog from "../modals/AddVideoModelDialog";
import DoclingModelsControl from "../settings/DoclingModelsControl";
import IdentityCheckControl from "../settings/IdentityCheckControl";
import RerankerControl from "../settings/RerankerControl";
import { ActionButton, ChoiceChips, ConfirmActionDialog } from "../settings/ui";
import { CommercialBlockChip, CommercialBlockNote, isCommercialBlocked, useCommercialAckRefresh } from "./CommercialBlock";
import { diskText, filterModels, isDownloadOf, kindCounts, sizeLabel } from "./modelLibrary";

const URL = "/api/settings/model-library";
const TRACKERS = Object.keys(DOWNLOAD_KINDS);
// The models Settings installs beside the feature that reads them, by the row's `control`.
const CONTROLS = { reranker: RerankerControl, docling: DoclingModelsControl, identity: IdentityCheckControl };

const errorText = (err) => formatUiError(err?.response?.data?.error) || err?.message || "";

/** The list's data, read again when a download ends or a license is confirmed. */
export const useModelLibrary = (enabled = true) => {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const versions = useModelDownloadsStore((s) => s.versions);
  const reload = useCallback(async () => {
    if (!enabled) return;
    setLoading(true);
    try {
      const res = await axios.get(URL);
      setData(res.data.data);
      setError("");
    } catch (err) {
      setError(errorText(err) || translate("models.shared.errorFetchingModels"));
    } finally {
      setLoading(false);
    }
  }, [enabled]);
  useCommercialAckRefresh(reload);
  useEffect(() => {
    reload();
  }, [reload, versions]);
  return { data, error, loading, reload };
};

/** "51 models installed, 413 GB on disk · 2.1 TB free of 3.9 TB". */
export const ModelLibrarySummary = ({ data }) => {
  const { t } = useUiTranslation();
  if (!data) return null;
  return (
    <Tooltip title={t("models.library.summaryTooltip")}>
      <Typography variant="body2" component="span" data-testid="model-library-summary">
        {t("models.library.summary", { count: data.installed_count, size: sizeLabel(data.installed_bytes) })}
        {diskText(data.disks, t).map((line) => ` · ${line}`)}
      </Typography>
    </Tooltip>
  );
};

const Progress = ({ status }) => {
  const { t } = useUiTranslation();
  const progress = status.progress || 0;
  return (
    <Box sx={{ width: 140 }}>
      <Typography variant="caption" noWrap>
        {status.status === "starting"
          ? t("models.shared.startingDots")
          : t("models.shared.progressSpeed", { progress, speed: status.speed_mbps || 0 })}
      </Typography>
      <LinearProgress variant={progress > 0 ? "determinate" : "indeterminate"} value={progress} sx={{ mt: 0.5 }} />
    </Box>
  );
};

const Row = ({ model, status, onInstall, onRemove, onOpenTraining, onChanged, showMessage }) => {
  const { t } = useUiTranslation();
  const Control = CONTROLS[model.control];
  const installed = model.state === "installed";
  const downloading = isDownloadOf(model, status, downloadModelOf);
  const incomplete = Object.entries(model.incomplete_files);
  const sizes = [
    model.size_bytes > 0 && t("models.library.onDisk", { size: sizeLabel(model.size_bytes) }),
    !installed && model.download_bytes > 0 && t("models.library.toDownload", { size: sizeLabel(model.download_bytes) }),
    model.shared_bytes > 0 &&
      t("models.library.sharedWith", { size: sizeLabel(model.shared_bytes), names: model.shared_with.join(", ") }),
  ].filter(Boolean);
  return (
    <Box
      data-testid={`model-row-${model.kind}-${model.id}`}
      sx={{ py: 1.25, borderBottom: 1, borderColor: "divider" }}
    >
      {/* On a phone a wide button goes under the name instead of squeezing it. */}
      <Box sx={{ display: "flex", alignItems: "flex-start", flexWrap: { xs: "wrap", sm: "nowrap" }, columnGap: 2, rowGap: 1 }}>
        <Box sx={{ flex: { xs: "1 1 140px", sm: 1 }, minWidth: 0 }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            <Typography variant="body1" sx={{ fontWeight: 500, wordBreak: "break-word" }}>
              {model.name}
            </Typography>
            <Chip size="small" variant="outlined" label={t(`models.library.kinds.${model.kind}`)} />
            {model.state === "partial" && (
              <Chip size="small" variant="outlined" color="warning" label={t("models.library.partial")} />
            )}
            {model.in_use && <Chip size="small" variant="outlined" label={t("models.library.inUse")} />}
            {model.gated && !installed && <Chip size="small" variant="outlined" label={t("models.audioFoundryModels.gated")} />}
          </Box>
          {sizes.length > 0 && (
            <Typography variant="caption" component="p" sx={{ color: "text.secondary" }}>
              {sizes.join(" · ")}
            </Typography>
          )}
          {model.description && (
            <Typography variant="body2" sx={{ color: "text.secondary", mt: 0.25 }}>
              {model.description}
            </Typography>
          )}
          {incomplete.length > 0 && (
            <Typography
              variant="caption"
              component="p"
              color="warning.main"
              title={incomplete.map(([file, reason]) => `${file}: ${reason}`).join("\n")}
            >
              {t("models.shared.filesIncomplete", { count: incomplete.length })}
            </Typography>
          )}
          {model.installs_with && !installed && (
            <Typography variant="body2" sx={{ color: "text.secondary", mt: 0.25 }}>
              {t("models.library.installsWith", { name: model.installs_with })}
            </Typography>
          )}
          <CommercialBlockNote row={model} />
        </Box>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, flexShrink: 0, ml: "auto" }}>
          <CommercialBlockChip row={model} />
          {downloading ? (
            <Progress status={status} />
          ) : installed ? (
            <Chip icon={<CheckCircleIcon />} label={t("models.shared.installed")} color="success" size="small" variant="outlined" />
          ) : isCommercialBlocked(model) || model.cast_base || Control ? null : model.tracker ? (
            <Button
              variant="outlined"
              size="small"
              startIcon={<CloudDownloadIcon />}
              onClick={() => onInstall(model)}
              disabled={Boolean(status?.is_downloading)}
            >
              {t("dialogs.shared.install")}
            </Button>
          ) : (
            <ActionButton onClick={onOpenTraining}>{t("models.library.openTraining")}</ActionButton>
          )}
          {/* The space stays when there is nothing to remove, so the column lines up. */}
          <Box sx={{ width: 30 }}>
            {model.removable && !downloading && (
              <Tooltip title={t("models.library.remove", { name: model.name })}>
                <IconButton size="small" aria-label={t("models.library.remove", { name: model.name })} onClick={() => onRemove(model)}>
                  <CloseIcon fontSize="small" />
                </IconButton>
              </Tooltip>
            )}
          </Box>
        </Box>
      </Box>
      {model.cast_base && !model.installs_with && !installed && (
        <Box sx={{ mt: 1 }}>
          <TrainAdapterInstall baseModelId={model.cast_base} onInstalled={onChanged} />
        </Box>
      )}
      {Control && !installed && !isCommercialBlocked(model) && (
        <Box sx={{ mt: 1 }}>
          <Control showMessage={showMessage} />
        </Box>
      )}
    </Box>
  );
};

/**
 * @param {boolean}  open
 * @param {string}   [kind]            the kind to open on; every kind when absent
 * @param {function} onClose
 * @param {function} showMessage       (message, severity)
 * @param {function} onOpenTraining    opens Training libraries, which the fine-tuning models install from
 */
const ModelLibraryDialog = ({ open, kind: openKind = "all", onClose, showMessage, onOpenTraining }) => {
  const { t } = useUiTranslation();
  const { data, error, loading, reload } = useModelLibrary(open);
  const statuses = useModelDownloadsStore((s) => s.statuses);
  const refreshAll = useModelDownloadsStore((s) => s.refreshAll);
  const markStarted = useModelDownloadsStore((s) => s.markStarted);
  const markChanged = useModelDownloadsStore((s) => s.markChanged);
  const [kind, setKind] = useState(openKind);
  const [state, setState] = useState("all");
  const [sort, setSort] = useState("name");
  const [search, setSearch] = useState("");
  const [adding, setAdding] = useState(null);
  const [ramWarn, setRamWarn] = useState(null);
  const [cardWarn, setCardWarn] = useState(null);
  const [removing, setRemoving] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const planFor = useRef(null);
  const content = useRef(null);

  useEffect(() => {
    if (!open) return;
    setKind(openKind);
    refreshAll();
  }, [open, openKind, refreshAll]);

  const models = useMemo(() => data?.models || [], [data]);
  const counts = useMemo(() => kindCounts(models), [models]);
  const shown = useMemo(() => filterModels(models, { kind, state, sort, search }), [models, kind, state, sort, search]);
  const kindOptions = [
    { value: "all", label: t("models.library.allKinds", { count: models.length }) },
    ...counts.map(([value, count]) => ({
      value,
      label: t("models.library.kindCount", { kind: t(`models.library.kinds.${value}`), count }),
    })),
  ];

  const install = async (model) => {
    const { startUrl, modelKey } = DOWNLOAD_KINDS[model.tracker];
    try {
      const res = await axios.post(startUrl, model.install_body);
      if (res.data.already_installed || res.data.data?.already_installed) {
        reload();
        return;
      }
      showMessage?.(t("models.shared.startedDownloadingDots", { name: model.name }), "info");
      const [reference] = Object.values(model.install_body);
      markStarted(
        model.tracker,
        { ...model.install_body, status: "starting", progress: 0, [modelKey]: res.data.data?.model_path || reference },
        model.name,
      );
    } catch (err) {
      if (offerNetworkAccess(err, () => install(model))) return;
      showMessage?.(
        errorText(err) || t("models.shared.errorStartingDownload"),
        err.response?.status === 409 ? "warning" : "error",
      );
    }
  };
  const cardGb = Math.round((data?.machine.vram_mb || 0) / 1024);
  const noGpu = Boolean(data?.machine.no_gpu);
  const requestInstall = (model) => {
    if (model.below_card_floor && (cardGb > 0 || noGpu)) setCardWarn(model);
    else if (model.fits_ram === false) setRamWarn(model);
    else install(model);
  };

  const entryUrl = (model) => `${URL}/${model.kind}/${model.id.split("/").map(encodeURIComponent).join("/")}`;

  // What would go is asked for first, so the confirmation names it.
  const askRemove = async (model) => {
    planFor.current = model.id;
    try {
      const res = await axios.get(entryUrl(model));
      if (planFor.current === model.id) setRemoving({ model, plan: res.data.data });
    } catch (err) {
      showMessage?.(errorText(err) || t("models.shared.couldNotRemove"), "warning");
    }
  };

  const remove = async () => {
    const { model, plan: shownPlan } = removing;
    setDeleting(true);
    let changed = false;
    try {
      const res = await axios.delete(entryUrl(model), { params: { fingerprint: shownPlan.fingerprint } });
      showMessage?.(t("models.library.removed", { name: model.name, size: sizeLabel(res.data.data.bytes) }), "success");
      if (model.tracker || model.control) markChanged(model.tracker || model.control);
      else reload();
    } catch (err) {
      changed = err?.response?.data?.error?.code === "PLAN_CHANGED";
      showMessage?.(errorText(err) || t("models.shared.couldNotRemove"), changed ? "warning" : "error");
      reload();
    } finally {
      setDeleting(false);
      setRemoving(null);
    }
    // Asked again with what would go now.
    if (changed) await askRemove(model);
  };

  // A changed filter starts from the top of its own results.
  useEffect(() => {
    if (content.current) content.current.scrollTop = 0;
  }, [kind, state, sort, search]);

  const plan = removing?.plan;
  const keeps = plan
    ? [
        plan.kept_for.length > 0 && t("models.library.keepsShared", { names: plan.kept_for.join(", ") }),
        plan.stays.length > 0 && t("models.library.keepsRow", { names: plan.stays.join(", ") }),
      ]
        .filter(Boolean)
        .join("; ")
    : "";
  const downloading = TRACKERS.some((tracker) => statuses[tracker]?.is_downloading);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle sx={{ pb: 1 }}>
        {t("models.library.title")}
        <Box sx={{ color: "text.secondary", lineHeight: 1.4, textTransform: "none", letterSpacing: "normal" }}>
          <ModelLibrarySummary data={data} />
        </Box>
      </DialogTitle>
      <DialogContent ref={content} dividers sx={{ height: "70vh", pt: 0 }}>
        <Box
          sx={{
            // On a phone the filters would cover half the list.
            position: { xs: "static", sm: "sticky" }, top: 0, zIndex: 1, bgcolor: "background.paper", backgroundImage: "inherit",
            py: 1.5, display: "flex", flexDirection: "column", gap: 1,
          }}
        >
          <Box sx={{ display: "flex", gap: 1, flexWrap: "wrap", alignItems: "center" }}>
            <TextField
              size="small"
              label={t("models.library.search")}
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              sx={{ flex: 1, minWidth: 180 }}
            />
            <TextField
              select
              size="small"
              label={t("models.library.sortLabel")}
              value={sort}
              onChange={(e) => setSort(e.target.value)}
              sx={{ minWidth: 180 }}
            >
              <MenuItem value="name">{t("models.library.sortName")}</MenuItem>
              <MenuItem value="size">{t("models.library.sortSize")}</MenuItem>
            </TextField>
            <ChoiceChips
              ariaLabel={t("models.library.stateLabel")}
              value={state}
              onChange={setState}
              options={[
                { value: "all", label: t("models.library.allStates") },
                { value: "installed", label: t("models.library.installedOnly") },
                { value: "available", label: t("models.library.availableOnly") },
              ]}
            />
          </Box>
          <ChoiceChips ariaLabel={t("models.library.kindLabel")} value={kind} onChange={setKind} options={kindOptions} />
        </Box>
        {error && <Alert severity="error" sx={{ mb: 1 }}>{error}</Alert>}
        {Object.entries(data?.problems || {}).map(([studio, reason]) => (
          <Alert key={studio} severity="warning" sx={{ mb: 1 }}>
            {t("models.library.notRead", { kind: t(`models.library.kinds.${studio}`), reason })}
          </Alert>
        ))}
        {downloading && (
          <Typography variant="caption" component="p" sx={{ color: "text.secondary", mb: 1 }}>
            {t("models.shared.continuesInBackground")}
          </Typography>
        )}
        {!data && loading && (
          <Box sx={{ display: "flex", justifyContent: "center", p: 4 }}>
            <CircularProgress />
          </Box>
        )}
        {shown.map((model) => (
          <Row
            key={`${model.kind}-${model.id}`}
            model={model}
            status={model.tracker ? statuses[model.tracker] : null}
            onInstall={requestInstall}
            onRemove={askRemove}
            onOpenTraining={onOpenTraining}
            onChanged={reload}
            showMessage={showMessage}
          />
        ))}
        {data && shown.length === 0 && (
          <Typography variant="body2" align="center" sx={{ color: "text.secondary", py: 4 }}>
            {t("models.library.noMatch")}
          </Typography>
        )}
      </DialogContent>
      <DialogActions sx={{ flexWrap: "wrap", rowGap: 1 }}>
        <ActionButton onClick={() => setAdding("image")}>{t("models.library.addImage")}</ActionButton>
        <ActionButton onClick={() => setAdding("video")}>{t("models.library.addVideo")}</ActionButton>
        <Box sx={{ flex: 1 }} />
        <Button onClick={onClose}>{t("dialogs.shared.close")}</Button>
      </DialogActions>
      <AddImageModelDialog
        open={adding === "image"}
        onClose={() => setAdding(null)}
        showMessage={showMessage}
        onAdded={() => {
          reload();
          refreshAll();
        }}
      />
      <AddVideoModelDialog
        open={adding === "video"}
        onClose={() => setAdding(null)}
        models={models.filter((m) => m.tracker === "video")}
        showMessage={showMessage}
        onAdded={() => {
          reload();
          refreshAll();
        }}
      />
      <ConfirmActionDialog
        open={Boolean(removing)}
        title={t("models.shared.removeTitle", { name: removing?.model.name || "" })}
        description={plan?.busy || t("models.library.removeDescription")}
        facts={
          plan
            ? [
                { label: t("models.library.frees"), value: sizeLabel(plan.bytes) },
                {
                  label: t("models.library.deletes"),
                  value: plan.paths.length ? (
                    <Box component="span" sx={{ display: "block", maxHeight: 180, overflowY: "auto", wordBreak: "break-all" }}>
                      {plan.paths.map((path) => (
                        <Box component="span" key={path} sx={{ display: "block" }}>{path}</Box>
                      ))}
                    </Box>
                  ) : (
                    t("models.library.ollamaStore")
                  ),
                },
                ...(plan.also.length
                  ? [{
                      label: t("models.library.alsoRemoves"),
                      value: t("models.library.alsoRemovesValue", { names: plan.also.join(", ") }),
                    }]
                  : []),
              ]
            : []
        }
        keeps={keeps || undefined}
        confirmLabel={t("dialogs.shared.remove")}
        confirmDisabled={Boolean(plan?.busy)}
        busy={deleting}
        onClose={() => setRemoving(null)}
        onConfirm={remove}
      />
      <ConfirmActionDialog
        open={Boolean(cardWarn)}
        reversible
        title={t(noGpu ? "models.shared.noCardTitle" : "models.videoModels.belowCardTitle", { name: cardWarn?.name || "" })}
        description={t(noGpu ? "models.shared.noCardDescription" : "models.videoModels.belowCardDescription", {
          need: cardWarn?.min_vram_gb || 0,
          have: cardGb,
          size: Number(((cardWarn?.download_bytes || 0) / 1e9).toFixed(1)),
        })}
        confirmLabel={t("models.videoModels.installAnyway")}
        onClose={() => setCardWarn(null)}
        onConfirm={() => {
          const model = cardWarn;
          setCardWarn(null);
          install(model);
        }}
      />
      <ConfirmActionDialog
        open={Boolean(ramWarn)}
        reversible
        title={t("models.imageModels.ramWarnTitle", { name: ramWarn?.name || "" })}
        description={ramWarn?.wsl_memory_gb
          ? t(ramWarn.app_memory_gb ? "models.imageModels.ramWarnAppSize" : "models.imageModels.ramWarnWslSize", { size: ramWarn.wsl_memory_gb })
          : data?.machine.app_memory_gb ? t("models.imageModels.ramWarnAppMenu", { size: data.machine.app_memory_gb })
            : data?.machine.wsl ? t("models.imageModels.ramWarnWsl") : t("models.imageModels.ramWarnDescription")}
        facts={[
          { label: t("models.imageModels.ramWarnNeeds"), value: `${ramWarn?.ram_gb || "?"} GB` },
          ...(data?.machine.app_ram_gb && ramWarn?.kind === "image"
            ? [{ label: t("models.imageModels.ramWarnApp"), value: `${data.machine.app_ram_gb} GB` }]
            : []),
          ...(data?.machine.ram_gb
            ? [{ label: t("models.imageModels.ramWarnHas"), value: `${data.machine.ram_gb} GB` }]
            : []),
        ]}
        confirmLabel={t("models.imageModels.installAnyway")}
        onClose={() => setRamWarn(null)}
        onConfirm={() => {
          const model = ramWarn;
          setRamWarn(null);
          install(model);
        }}
      />
    </Dialog>
  );
};

export default ModelLibraryDialog;
