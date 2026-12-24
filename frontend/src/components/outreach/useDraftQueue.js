import { useCallback, useRef, useState } from "react";
import { fetchDraftPage } from "../../api/outreachService";

// Refresh every visible page together. An older polling request must never
// replace a newer response or undo a Load more click.
export function useDraftQueue(path, onError) {
  const [rows, setRows] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const pages = useRef(1);
  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    const id = ++sequence.current;
    setLoading(true);
    try {
      const results = await Promise.all(
        Array.from({ length: pages.current }, (_, i) => fetchDraftPage(path, i + 1)),
      );
      if (id !== sequence.current) return;
      const first = results[0];
      const items = results.flatMap((result) => result.items);
      setRows([...new Map(items.map((row) => [row.id, row])).values()]);
      setTotal(first.total);
      pages.current = Math.max(1, Math.min(pages.current, Math.ceil(first.total / first.page_size)));
    } catch (error) {
      if (id === sequence.current) onError(error);
    } finally {
      if (id === sequence.current) setLoading(false);
    }
  }, [path, onError]);

  const loadMore = () => {
    pages.current += 1;
    return refresh();
  };
  return { rows, total, loading, refresh, loadMore };
}
