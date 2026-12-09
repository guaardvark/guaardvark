// frontend/src/components/settings/IndexProfileChips.jsx
// Index profiles as state chips: one corpus, several derived projections.
// `default` is the base index and always on. Switching another profile on
// builds its own table from every indexed document (a background job shown in
// the footer), keeps it current, and its reader (chat, MCP clients) uses it once
// the build has finished. Clearing a projection lives in the danger zone
// (RebuildIndexDialog), not here.

import React, { useCallback, useEffect, useRef, useState } from "react";
import { CircularProgress } from "@mui/material";
import { Hint, Line, SettingChip } from "./ui";
import { useOptionalProgressSelector } from "../../contexts/UnifiedProgressContext";
import { translate, uiLocale, useUiTranslation } from "../../i18n";

export const fmtBytes = (n) => {
  if (!n || n < 1024) return translate("settingsSections.units.b", { size: n || 0 });
  const units = [
    (size) => translate("settingsSections.units.kb", { size }),
    (size) => translate("settingsSections.units.mb", { size }),
    (size) => translate("settingsSections.units.gb", { size }),
  ];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return units[i](v.toFixed(1));
};

export const describeProjection = (p) => {
  const proj = p?.projection || {};
  if (!proj.exists) return translate("settingsSections.indexProfiles.notBuilt");
  return translate("settingsSections.indexProfiles.projection", {
    rows: (proj.rows ?? 0).toLocaleString(uiLocale()),
    size: fmtBytes(proj.size_bytes),
  });
};

const TERMINAL_JOB = new Set(["complete", "end", "error", "cancelled", "failed"]);

/** Documents processed so far in a build record (written, failed, without text). */
const processedOf = (build) =>
  (build?.done || 0) + (build?.failed || 0) + (build?.skipped || 0);

/** The chip's trailing text: what the profile's table holds or how its build stands. */
export const describeProfile = (p, live) => {
  const build = p?.build || {};
  const fmt = (n) => Number(n || 0).toLocaleString(uiLocale());
  if (!p?.base && build.status === "building") {
    const processed = live?.processed ?? processedOf(build);
    const total = live?.total ?? build.total;
    return build.waiting
      ? translate("settingsSections.indexProfiles.buildingPaused", { done: fmt(processed), total: fmt(total) })
      : translate("settingsSections.indexProfiles.building", { done: fmt(processed), total: fmt(total) });
  }
  if (!p?.base && build.status === "failed") return translate("settingsSections.indexProfiles.buildFailed");
  if (!p?.base && !p?.active) return translate("settingsSections.indexProfiles.off");
  return describeProjection(p);
};

const readerNames = (consumers) =>
  (consumers || []).map((c) => translate(`settingsSections.indexProfiles.reader.${c}`)).join(", ");

/** The tooltip's last sentence: who reads the profile now, or why nothing does. */
export const profileStatusNote = (p) => {
  const build = p?.build || {};
  if (p?.base) {
    return p.read_by?.length
      ? translate("settingsSections.indexProfiles.baseNote", { readers: readerNames(p.read_by) })
      : translate("settingsSections.indexProfiles.baseNoteAll");
  }
  const readers = readerNames(p?.reader_of);
  if (!p?.active) return translate("settingsSections.indexProfiles.offNote", { readers });
  if (build.status === "building") {
    if (!build.waiting) return translate("settingsSections.indexProfiles.buildingNote", { readers });
    return build.waiting === "gpu_busy"
      ? translate("settingsSections.indexProfiles.waitingGpuNote", { readers })
      : translate("settingsSections.indexProfiles.buildingPausedNote", { readers });
  }
  if (build.status === "failed") {
    return translate("settingsSections.indexProfiles.failedNote", { error: build.error || "" });
  }
  return translate("settingsSections.indexProfiles.builtNote", { readers });
};

/**
 * @param {function} [onLoaded]   receives the profile list on every load
 * @param {any}      [reloadKey]  change it to force a reload (after a rebuild)
 * @param {function} [showMessage]
 * @param {function} [onEdit]      receives the profile; the chip shows a gear
 */
const IndexProfileChips = ({ onLoaded, reloadKey, showMessage, onEdit }) => {
  const { t } = useUiTranslation();
  const [profiles, setProfiles] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await fetch("/api/settings/index_profiles");
      const body = await res.json();
      if (!res.ok) throw new Error(body?.error || t("settingsSections.indexProfiles.loadFailed"));
      const list = body?.data?.profiles || body?.profiles || [];
      setProfiles(list);
      onLoaded?.(list);
    } catch (e) {
      setError(e.message || t("settingsSections.indexProfiles.loadIndexFailed"));
    } finally {
      setLoading(false);
    }
  }, [onLoaded]);

  useEffect(() => {
    load();
  }, [load, reloadKey]);

  // A running build reports through its footer job; the chip follows that job
  // and reloads the profiles once it ends.
  const buildJobs = useOptionalProgressSelector(
    (state) => {
      const out = [];
      for (const job of state.activeProcesses.values()) {
        if (job?.additional_data?.operation === "index_profile_build") out.push(job);
      }
      return out;
    },
    (a, b) => a.length === b.length && a.every((job, i) => job === b[i]),
  );
  const liveFor = (name) => {
    const job = buildJobs.find((j) => j.additional_data?.profile === name && !TERMINAL_JOB.has(String(j.status || "").toLowerCase()));
    if (!job) return null;
    const ad = job.additional_data || {};
    return ad.processed != null ? { processed: ad.processed, total: ad.total } : null;
  };
  const settled = useRef(new Set());
  useEffect(() => {
    let ended = false;
    for (const job of buildJobs) {
      const key = job.job_id || job.id;
      if (TERMINAL_JOB.has(String(job.status || "").toLowerCase()) && !settled.current.has(key)) {
        settled.current.add(key);
        ended = true;
      }
    }
    if (ended) load();
  }, [buildJobs, load]);

  const toggle = async (name, next) => {
    const active = profiles.filter((p) => (p.name === name ? next : p.active)).map((p) => p.name);
    setBusy(name);
    setError("");
    try {
      const res = await fetch("/api/settings/index_profiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        await load();
        // A build that would not fit on the disk is refused with the numbers.
        const reason = body?.message || body?.error || t("settingsSections.indexProfiles.updateFailed");
        if (res.status === 409) {
          showMessage?.(reason, "warning");
          return;
        }
        throw new Error(reason);
      }
      await load();
      showMessage?.(
        next
          ? t("settingsSections.indexProfiles.activated", { name })
          : t("settingsSections.indexProfiles.deactivated", { name }),
        "info",
      );
    } catch (e) {
      setError(e.message || t("settingsSections.indexProfiles.updateProfilesFailed"));
    } finally {
      setBusy("");
    }
  };

  if (loading && profiles.length === 0) return <CircularProgress size={16} />;

  return (
    <Line>
      {profiles.map((p) => (
        <SettingChip
          key={p.name}
          label={p.name}
          on={!!p.active}
          locked={!!p.base}
          disabled={busy === p.name}
          note={describeProfile(p, liveFor(p.name))}
          tooltip={
            (p.description ? `${p.description} ` : "") +
            t("settingsSections.indexProfiles.settingsSummary", {
              topK: p.top_k,
              window: p.context_window_chunks,
              rerank: p.rerank
                ? t("settingsSections.indexProfiles.rerankOn")
                : t("settingsSections.indexProfiles.rerankOff"),
            }) +
            " " +
            profileStatusNote(p)
          }
          onToggle={(next) => toggle(p.name, next)}
          onSettings={onEdit ? () => onEdit(p) : undefined}
          testId={`index-profile-${p.name}`}
        />
      ))}
      {error && <Hint sx={{ color: "error.main" }}>{error}</Hint>}
    </Line>
  );
};

export default IndexProfileChips;
