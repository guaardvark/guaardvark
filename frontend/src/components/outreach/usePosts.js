// Posts sent through connected accounts (a publish from Media, chat, MCP or a
// schedule), for the Outreach page's lists. They sit beside the outreach
// drafts: waiting for approval, going out, and finished.
import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchConnections, fetchProviders, fetchPublishes } from "../../api/connectionsService";
import { onDataChanged } from "../../api/liveChanges";

// Which Outreach list a post belongs in, by its status.
export const POST_VIEW = Object.freeze({
  awaiting_approval: "waiting",
  queued: "queue",
  processing: "queue",
  scheduled: "queue",
  posted: "history",
  failed: "history",
  rejected: "history",
  cancelled: "history",
  deleted: "history",
});

// The outreach history filter a finished post answers to.
export const POST_HISTORY_FILTER = Object.freeze({
  posted: "posted",
  deleted: "posted",
  failed: "aborted",
  rejected: "rejected",
  cancelled: "rejected",
});

export const postKey = (record) => `post:${record.id}`;

export function usePosts() {
  const [records, setRecords] = useState([]);
  const [connections, setConnections] = useState([]);
  const [specs, setSpecs] = useState({});
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const [rows, conns, providerSpecs] = await Promise.all([
        fetchPublishes({ limit: 200 }),
        fetchConnections(),
        fetchProviders("social"),
      ]);
      setRecords(Array.isArray(rows) ? rows : []);
      setConnections(conns);
      setSpecs(Object.fromEntries(providerSpecs.map((s) => [s.provider, s])));
      setError(null);
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    load();
    return onDataChanged(["publishes"], load);
  }, [load]);

  const byView = useMemo(() => {
    const out = { waiting: [], queue: [], history: [] };
    for (const record of records) {
      const view = POST_VIEW[record.status];
      if (view) out[view].push(record);
    }
    return out;
  }, [records]);

  const accountName = useCallback(
    (record) => {
      const match = connections.find((c) => c.id === record.connection_id);
      return match?.display_name || match?.handle || match?.account_slug || record.platform;
    },
    [connections],
  );

  return { records, byView, connections, specs, accountName, error, reload: load };
}
