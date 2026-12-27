// frontend/src/components/models/modelLibrary.js
// The Model library's list logic, apart from how it is drawn.

// The order the kind filters are shown in.
const KIND_ORDER = [
  "image", "editing", "video", "lora", "audio", "voice", "speech", "upscaling", "chat", "embedding", "documents", "training", "helper",
];

/** 413_000_000_000 → "413 GB". Decimal units, as model pages and disks are labeled. */
export const sizeLabel = (bytes) => {
  const units = [["TB", 1e12], ["GB", 1e9], ["MB", 1e6]];
  const [unit, size] = units.find(([, n]) => bytes >= n) || ["MB", 1e6];
  const value = bytes / size;
  return `${Number(value.toFixed(value < 10 ? 1 : 0))} ${unit}`;
};

/** One line per disk the models live on; the disk is named only when there are several. */
export const diskText = (disks, t) =>
  (disks || []).map((d) =>
    t(disks.length > 1 ? "models.library.freeOn" : "models.library.free", {
      path: d.path,
      free: sizeLabel(d.free_bytes),
      total: sizeLabel(d.total_bytes),
    }),
  );

/** [[kind, rows of that kind]], for the kinds in the list. */
export const kindCounts = (models) =>
  KIND_ORDER.map((kind) => [kind, models.filter((m) => m.kind === kind).length]).filter(([, count]) => count > 0);

const shownSize = (m) => (m.state === "available" ? m.download_bytes : m.size_bytes);

/** The rows the filters leave. A partly installed model is under both states: it takes space, and it can be installed. */
export const filterModels = (models, { kind = "all", state = "all", sort = "name", search = "" }) => {
  const words = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rows = models.filter((m) => {
    if (kind !== "all" && m.kind !== kind) return false;
    if (state !== "all" && m.state !== state && m.state !== "partial") return false;
    const text = `${m.name} ${m.id} ${m.description}`.toLowerCase();
    return words.every((word) => text.includes(word));
  });
  return rows.sort((a, b) => (sort === "size" && shownSize(b) - shownSize(a)) || a.name.localeCompare(b.name));
};

/** Whether the running download of the row's tracker is this row's. */
export const isDownloadOf = (model, status, modelOf) => {
  if (!model.tracker || !status?.is_downloading) return false;
  const current = modelOf(model.tracker, status);
  if (!current || (current !== model.id && !Object.values(model.install_body).includes(current))) return false;
  // Two voice engines may use one id ("base"): the type tells them apart.
  const type = model.install_body.model_type;
  return !type || !status.model_type || status.model_type === type;
};
