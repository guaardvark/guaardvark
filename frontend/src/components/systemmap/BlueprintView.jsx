// frontend/src/components/systemmap/BlueprintView.jsx
//
// The Blueprint card of the System Map page: which processes run Guaardvark's
// code (the backend, each Celery worker, beat), the queues each consumes, and
// how their tasks share the GPU; then any route or Celery task drawn as a tree
// from its entry to the worker processes and the GPU. The data is the
// backend's (GET /api/system-map/blueprint), the same views the system_map_query
// tool answers with in its runtime and flow modes.

import React, { useCallback, useEffect, useState } from "react";
import { Box, Button, CircularProgress, Stack, TextField, Typography } from "@mui/material";
import AccountTreeIcon from "@mui/icons-material/AccountTreeOutlined";
import { fetchBlueprint } from "../../api/systemMapService";
import { useMapPalette } from "./palette";
import { useUiTranslation } from "../../i18n";

const EXAMPLES = ["POST /api/long-shot/<pid>/segments", "social_outreach.tick_reddit_outreach"];
const UNGUARDED = "can call a model with no GPU check";

function ProcessCard({ p, selected, onSelect, P, t }) {
  const c = p.counts || {};
  const facts = [];
  if (p.routes) facts.push(t("systemMap.blueprint.routes", { count: p.routes }));
  if (p.schedules) facts.push(t("systemMap.blueprint.schedules", { count: p.schedules }));
  if (c.tasks) facts.push(t("systemMap.blueprint.tasks", { count: c.tasks }));
  const gpu = [];
  if (c.claims_gpu) gpu.push(t("systemMap.blueprint.claims", { count: c.claims_gpu }));
  if (c.waits_or_skips) gpu.push(t("systemMap.blueprint.waits", { count: c.waits_or_skips }));
  if (c.checks_gpu) gpu.push(t("systemMap.blueprint.checks", { count: c.checks_gpu }));
  return (
    <Box
      role="button"
      tabIndex={0}
      onClick={() => onSelect(p.name)}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onSelect(p.name);
        }
      }}
      sx={{
        cursor: "pointer",
        minWidth: 190,
        flex: "1 1 190px",
        p: 1,
        borderRadius: 1,
        border: `1px solid ${selected ? P.ink(0.6) : P.ink(0.15)}`,
        bgcolor: selected ? P.ink(0.06) : "transparent",
      }}
    >
      <Typography sx={{ fontSize: "0.8rem", fontWeight: 600, color: P.ink(0.95) }}>
        {t(`systemMap.blueprint.kind.${p.kind.replace(" ", "_")}`, { name: p.name })}
      </Typography>
      <Typography sx={{ fontSize: "0.66rem", color: P.ink(0.55) }}>
        {p.on_demand ? t("systemMap.blueprint.onDemand") : t("systemMap.blueprint.startedBy", { file: p.started_by })}
        {p.hides_gpu ? ` · ${t("systemMap.blueprint.noGpu")}` : ""}
        {p.nice ? ` · nice +${p.nice}` : ""}
      </Typography>
      {p.queues?.length > 0 && (
        <Typography sx={{ fontSize: "0.66rem", color: P.ink(0.7), mt: 0.4, fontFamily: "monospace" }}>
          {p.queues.join(" · ")}
        </Typography>
      )}
      {facts.length > 0 && (
        <Typography sx={{ fontSize: "0.68rem", color: P.ink(0.8), mt: 0.4 }}>{facts.join(" · ")}</Typography>
      )}
      {gpu.length > 0 && (
        <Typography sx={{ fontSize: "0.66rem", color: P.ink(0.6) }}>{gpu.join(" · ")}</Typography>
      )}
      {c.unguarded > 0 && (
        <Typography sx={{ fontSize: "0.66rem", color: P.warn(0.95), fontWeight: 600 }}>
          {t("systemMap.blueprint.unguarded", { count: c.unguarded })}
        </Typography>
      )}
    </Box>
  );
}

function TreeNode({ node, P, onPick, depth = 0 }) {
  const color = {
    gpu: P.warn(0.9),
    model: P.warn(0.75),
    note: P.ink(0.5),
  }[node.kind] || P.ink(0.95);
  const pickable = node.kind === "task";
  return (
    <Box sx={{ ml: depth ? 1.5 : 0, pl: depth ? 1 : 0, borderLeft: depth ? `1px solid ${P.ink(0.18)}` : "none" }}>
      <Box sx={{ py: 0.3 }}>
        <Typography
          component="span"
          onClick={pickable ? () => onPick(node.label) : undefined}
          sx={{
            fontSize: "0.74rem",
            fontWeight: node.kind === "route" || node.kind === "task" ? 600 : 400,
            fontFamily: node.kind === "route" || node.kind === "task" || node.kind === "handler" ? "monospace" : "inherit",
            color,
            cursor: pickable ? "pointer" : "default",
          }}
        >
          {node.label}
        </Typography>
        {node.file && (
          <Typography component="span" sx={{ fontSize: "0.64rem", color: P.ink(0.45), ml: 0.8, fontFamily: "monospace" }}>
            {node.file}
          </Typography>
        )}
        {node.detail && (
          <Typography sx={{ fontSize: "0.66rem", color: P.ink(0.6) }}>{node.detail}</Typography>
        )}
      </Box>
      {(node.children || []).map((child, i) => (
        <TreeNode key={`${child.label}-${i}`} node={child} P={P} onPick={onPick} depth={depth + 1} />
      ))}
    </Box>
  );
}

export default function BlueprintView() {
  const { t } = useUiTranslation();
  const P = useMapPalette();
  const [runtime, setRuntime] = useState(null);
  const [selected, setSelected] = useState(null);
  const [q, setQ] = useState("");
  const [flow, setFlow] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async (query = "") => {
    setBusy(true);
    setError(null);
    try {
      const data = await fetchBlueprint({ q: query });
      if (data?.status === "computing") {
        setError(t("systemMap.blueprint.computing"));
      } else {
        setRuntime(data?.runtime || null);
        setFlow(query ? data?.flow || null : null);
      }
    } catch (e) {
      setError(e?.message || String(e));
    } finally {
      setBusy(false);
    }
  }, [t]);

  useEffect(() => {
    load();
  }, [load]);

  const show = (value) => {
    const v = (value ?? q).trim();
    setQ(v);
    if (v) load(v);
  };

  const proc = runtime?.processes?.find((p) => p.name === selected);

  return (
    <Box sx={{ display: "flex", flexDirection: "column", height: "100%", overflow: "hidden" }}>
      <Box sx={{ px: 1.5, pt: 1.5, pb: 1 }}>
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <AccountTreeIcon sx={{ color: P.ink(0.7), fontSize: 16 }} />
          <Typography variant="caption" sx={{ color: P.ink(0.6), fontSize: "0.7rem" }}>
            {t("systemMap.blueprint.intro")}
          </Typography>
          {busy && <CircularProgress size={12} />}
        </Stack>
      </Box>
      <Box sx={{ flex: 1, overflowY: "auto", px: 1.5, pb: 1.5 }}>
        {error && (
          <Typography sx={{ fontSize: "0.72rem", color: P.warn(0.9), mb: 1 }}>{error}</Typography>
        )}
        {runtime && !runtime.available && (
          <Typography sx={{ fontSize: "0.72rem", color: P.ink(0.6) }}>{t("systemMap.blueprint.unavailable")}</Typography>
        )}
        {runtime?.available && (
          <>
            <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1 }}>
              {runtime.processes.map((p) => (
                <ProcessCard
                  key={p.name}
                  p={p}
                  selected={p.name === selected}
                  onSelect={(name) => setSelected(name === selected ? null : name)}
                  P={P}
                  t={t}
                />
              ))}
            </Stack>
            {runtime.unconsumed?.length > 0 && (
              <Typography sx={{ fontSize: "0.7rem", color: P.danger(0.9), mt: 1 }}>
                {t("systemMap.blueprint.unconsumed", { tasks: runtime.unconsumed.join(", ") })}
              </Typography>
            )}
            {proc && proc.tasks?.length > 0 && (
              <Box sx={{ mt: 1.2 }}>
                <Typography sx={{ fontSize: "0.7rem", color: P.ink(0.6), mb: 0.5 }}>
                  {t("systemMap.blueprint.taskListIntro", { name: proc.name })}
                </Typography>
                {proc.tasks.map((task) => (
                  <Box
                    key={task.name}
                    onClick={() => show(task.name)}
                    sx={{ display: "flex", gap: 1, py: 0.2, cursor: "pointer", alignItems: "baseline" }}
                  >
                    <Typography sx={{ fontSize: "0.7rem", fontFamily: "monospace", color: P.ink(0.9) }}>
                      {task.name}
                    </Typography>
                    <Typography sx={{ fontSize: "0.64rem", color: P.ink(0.45) }}>{task.queue}</Typography>
                    {task.gpu && (
                      <Typography
                        sx={{ fontSize: "0.64rem", color: task.gpu === UNGUARDED ? P.warn(0.95) : P.ink(0.6) }}
                      >
                        {task.gpu}
                      </Typography>
                    )}
                  </Box>
                ))}
              </Box>
            )}
          </>
        )}

        <Box sx={{ mt: 2 }}>
          <Typography sx={{ fontSize: "0.72rem", color: P.ink(0.7), mb: 0.6 }}>
            {t("systemMap.blueprint.flowIntro")}
          </Typography>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
            <TextField
              size="small"
              fullWidth
              value={q}
              placeholder={EXAMPLES[0]}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") show();
              }}
              inputProps={{ style: { fontFamily: "monospace", fontSize: "0.75rem" } }}
            />
            <Button size="small" variant="outlined" onClick={() => show()} disabled={!q.trim() || busy}>
              {t("systemMap.blueprint.show")}
            </Button>
          </Stack>
          <Stack direction="row" spacing={1} sx={{ mt: 0.6, flexWrap: "wrap" }}>
            {EXAMPLES.map((ex) => (
              <Typography
                key={ex}
                onClick={() => show(ex)}
                sx={{ fontSize: "0.64rem", fontFamily: "monospace", color: P.ink(0.5), cursor: "pointer" }}
              >
                {ex}
              </Typography>
            ))}
          </Stack>
          {flow?.error && (
            <Typography sx={{ fontSize: "0.72rem", color: P.warn(0.9), mt: 1 }}>{flow.error}</Typography>
          )}
          {flow?.root && (
            <Box sx={{ mt: 1.2 }}>
              <TreeNode node={flow.root} P={P} onPick={show} />
              <Typography sx={{ fontSize: "0.62rem", color: P.ink(0.4), mt: 1 }}>
                {t("systemMap.blueprint.staticNote")}
              </Typography>
            </Box>
          )}
        </Box>
      </Box>
    </Box>
  );
}
