import { useEffect, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

let profileRequest = null;

/** Reads the hardware profile start.sh writes, once per page load. */
function loadHardwareProfile() {
  if (!profileRequest) {
    profileRequest = fetch(`${API_BASE}/node/hardware-profile`)
      .then((res) => (res.ok ? res.json() : null))
      .catch(() => null);
  }
  return profileRequest;
}

/** Forget the cached profile (tests). */
export function resetHardwareProfileCache() {
  profileRequest = null;
}

/**
 * True when this machine's hardware profile reports no GPU at all
 * (gpu.vendor "none"). False while loading, when the profile is missing,
 * and on any GPU, so nothing is claimed that the profile does not say.
 */
export default function useNoGpu() {
  const [noGpu, setNoGpu] = useState(false);
  useEffect(() => {
    let alive = true;
    loadHardwareProfile().then((hw) => {
      if (alive) setNoGpu(hw?.gpu?.vendor === "none");
    });
    return () => {
      alive = false;
    };
  }, []);
  return noGpu;
}
