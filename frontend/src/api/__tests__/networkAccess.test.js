import { afterEach, describe, expect, it, vi } from "vitest";
import axios from "axios";
import { handleResponse } from "../apiClient";
import {
  installNetworkAccessWatch,
  NETWORK_ACCESS_BLOCKED_EVENT,
  networkAccessBlockOf,
  offerNetworkAccess,
  wasOffered,
} from "../networkAccess";

const REFUSAL = {
  error: "Network Access is off, so Guaardvark cannot reach huggingface.co to install this model. Set Network Access to Internet in Settings to allow it.",
  code: "network_access_off",
  needed: "internet",
  purpose: "model-install",
  mode: "off",
  host: "huggingface.co",
};

const jsonResponse = (status, body, url = "http://localhost/api/models/download") => {
  const response = new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  Object.defineProperty(response, "url", { value: url });
  return response;
};

const listen = () => {
  const seen = [];
  const listener = (event) => seen.push(event.detail);
  window.addEventListener(NETWORK_ACCESS_BLOCKED_EVENT, listener);
  return { seen, stop: () => window.removeEventListener(NETWORK_ACCESS_BLOCKED_EVENT, listener) };
};

describe("networkAccessBlockOf", () => {
  it("reads the refusal wherever it arrives", () => {
    const block = { ...REFUSAL, message: REFUSAL.error };
    delete block.error;
    expect(networkAccessBlockOf(REFUSAL)).toEqual(block);
    expect(networkAccessBlockOf({ data: REFUSAL })).toEqual(block);
    expect(networkAccessBlockOf({ response: { data: REFUSAL } })).toEqual(block);
    expect(networkAccessBlockOf({ status: "error", additional_data: { network_access: REFUSAL } })).toEqual(block);
    expect(networkAccessBlockOf({ success: false, error: "x", network_access: REFUSAL })).toEqual(block);
  });

  it("is null for anything else, including the web search switch", () => {
    expect(networkAccessBlockOf(null)).toBeNull();
    expect(networkAccessBlockOf("Network Access is off")).toBeNull();
    expect(networkAccessBlockOf({ code: "api_key_required", error: "x" })).toBeNull();
    expect(networkAccessBlockOf({ network_access: { code: "web_search_off", error: "x" } })).toBeNull();
  });

  it("asks for Internet unless the refusal says Local network", () => {
    expect(networkAccessBlockOf({ ...REFUSAL, needed: "local" }).needed).toBe("local");
    expect(networkAccessBlockOf({ ...REFUSAL, needed: "nonsense" }).needed).toBe("internet");
  });
});

describe("a refused request", () => {
  afterEach(() => vi.restoreAllMocks());

  it("keeps the server's sentence and the refusal on the error handleResponse throws", async () => {
    const error = await handleResponse(jsonResponse(409, REFUSAL), { quiet: true }).catch((e) => e);
    expect(error.status).toBe(409);
    expect(error.message).toBe(REFUSAL.error);
    expect(error.networkAccess.needed).toBe("internet");
  });

  it("is announced from fetch, and the caller still gets the response", async () => {
    const target = { fetch: vi.fn(async () => jsonResponse(409, REFUSAL)) };
    installNetworkAccessWatch({ target });
    const { seen, stop } = listen();
    const response = await target.fetch("/api/models/download", { method: "POST" });
    expect((await response.json()).code).toBe("network_access_off");
    await vi.waitFor(() => expect(seen).toHaveLength(1));
    stop();
    expect(seen[0].block.host).toBe("huggingface.co");
    expect(seen[0].offered).toBe(false);
  });

  it("is not announced from another host or for other answers", async () => {
    const target = { fetch: vi.fn(async () => jsonResponse(409, REFUSAL, "https://example.com/api/x")) };
    installNetworkAccessWatch({ target, isBackendUrl: (url) => url.startsWith("http://localhost/") });
    const ok = { fetch: vi.fn(async () => jsonResponse(200, { success: true })) };
    installNetworkAccessWatch({ target: ok });
    const { seen, stop } = listen();
    await target.fetch("https://example.com/api/x");
    await ok.fetch("/api/models");
    await new Promise((resolve) => setTimeout(resolve, 20));
    stop();
    expect(seen).toHaveLength(0);
  });

  it("is announced from axios and marked on the error", async () => {
    const instance = axios.create();
    instance.defaults.adapter = async (config) => {
      const error = new Error("Request failed with status code 409");
      error.config = config;
      error.response = { status: 409, data: REFUSAL, headers: {}, config };
      throw error;
    };
    installNetworkAccessWatch({ axios: instance, target: null });
    const { seen, stop } = listen();
    const error = await instance.post("/api/ollama-models/pull").catch((e) => e);
    stop();
    expect(error.networkAccess.needed).toBe("internet");
    expect(seen).toHaveLength(1);
  });
});

describe("offerNetworkAccess", () => {
  it("offers the button with the retry for a refusal, and nothing otherwise", () => {
    const { seen, stop } = listen();
    const retry = vi.fn();
    const error = Object.assign(new Error(REFUSAL.error), { status: 409, data: REFUSAL });
    expect(offerNetworkAccess(error, retry)).toBe(true);
    expect(wasOffered(error)).toBe(true);
    expect(offerNetworkAccess(new Error("disk full"), retry)).toBe(false);
    stop();
    expect(seen).toHaveLength(1);
    expect(seen[0].offered).toBe(true);
    expect(seen[0].retry).toBe(retry);
    expect(retry).not.toHaveBeenCalled();
  });
});
