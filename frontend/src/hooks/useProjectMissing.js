// frontend/src/hooks/useProjectMissing.js
//
// Whether a project id taken from the address names no project. True only
// when the server answers 404; an offline backend or a slow answer is not
// read as "missing".
import { useEffect, useState } from "react";
import { BASE_URL } from "../api/apiClient";

const useProjectMissing = (projectId) => {
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    setMissing(false);
    if (!projectId) return undefined;
    let cancelled = false;
    fetch(`${BASE_URL}/projects/${encodeURIComponent(projectId)}`)
      .then((res) => {
        if (!cancelled) setMissing(res.status === 404);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  return missing;
};

export default useProjectMissing;
