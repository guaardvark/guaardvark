// The dev/preview server's Network Access gate (frontend/networkAccessGate.js).
import { describe, expect, it } from "vitest";
import { CACHE_MS, REFUSED_CODE, createNetworkAccessGate, normalizeAddress } from "../../networkAccessGate.js";

const REFUSAL = { code: REFUSED_CODE, error: "Network Access on box is set to This machine only, so other devices cannot use Guaardvark." };

function rig(answers) {
  let now = 0;
  const asked = [];
  const ask = async (address) => {
    asked.push(address);
    const answer = answers[address];
    if (answer instanceof Error) throw answer;
    return answer || null;
  };
  const gate = createNetworkAccessGate(ask, { now: () => now, isThisMachine: (a) => a === "127.0.0.1" });
  const request = async (address, url = "/") => {
    const res = { headers: {}, setHeader(k, v) { this.headers[k] = v; }, end(body) { this.body = body; } };
    let passed = false;
    await gate({ socket: { remoteAddress: address }, url }, res, () => { passed = true; });
    return { passed, res };
  };
  return { request, asked, advance: (ms) => { now += ms; } };
}

describe("network access gate", () => {
  it("serves this machine without asking", async () => {
    const r = rig({});
    expect((await r.request("::ffff:127.0.0.1")).passed).toBe(true);
    expect(r.asked).toEqual([]);
  });

  it("answers a refused device with the backend's sentence", async () => {
    const r = rig({ "192.168.1.20": REFUSAL });
    const { passed, res } = await r.request("192.168.1.20");
    expect(passed).toBe(false);
    expect(res.statusCode).toBe(403);
    expect(res.body).toContain("set to This machine only");
  });

  it("leaves /api and /socket.io to the backend", async () => {
    const r = rig({ "192.168.1.20": REFUSAL });
    expect((await r.request("192.168.1.20", "/api/chat")).passed).toBe(true);
    expect((await r.request("192.168.1.20", "/socket.io/?EIO=4")).passed).toBe(true);
    expect(r.asked).toEqual([]);
  });

  it("asks again once the answer is older than CACHE_MS", async () => {
    const r = rig({ "10.0.0.5": null });
    await r.request("10.0.0.5");
    await r.request("10.0.0.5");
    expect(r.asked.length).toBe(1);
    r.advance(CACHE_MS + 1);
    await r.request("10.0.0.5");
    expect(r.asked.length).toBe(2);
  });

  it("refuses a device it has no answer for while the backend is down", async () => {
    const r = rig({ "10.0.0.6": new Error("ECONNREFUSED") });
    const { passed, res } = await r.request("10.0.0.6");
    expect(passed).toBe(false);
    expect(res.statusCode).toBe(503);
  });

  it("normalizes mapped IPv4 and scoped IPv6 addresses", () => {
    expect(normalizeAddress("::FFFF:192.168.1.2")).toBe("192.168.1.2");
    expect(normalizeAddress("fe80::1%eth0")).toBe("fe80::1");
  });
});
