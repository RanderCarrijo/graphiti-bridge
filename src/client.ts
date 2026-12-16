import { request } from "node:http";

export interface Settings {
  port: number;
  vaultId: string;
  secretName: string;
}

export const DEFAULTS: Settings = { port: 18180, vaultId: "", secretName: "" };

export function parseSettings(value: unknown): Settings {
  const data = value && typeof value === "object" ? value as Partial<Settings> : {};
  return {
    port: Number.isInteger(data.port) && data.port! >= 1024 && data.port! <= 65535 ? data.port! : DEFAULTS.port,
    vaultId: typeof data.vaultId === "string" ? data.vaultId : "",
    secretName: typeof data.secretName === "string" ? data.secretName : "",
  };
}

export interface WorkflowHealth {
  database: "healthy" | "unavailable";
  projection: "enabled" | "disabled" | "unavailable";
  ingestion: "running" | "disabled" | "unavailable";
}

export interface Status {
  version: 1;
  vault_id: string;
  groups: string[];
  capabilities: { search: boolean; projection: boolean; ingestion: boolean };
  workflow?: WorkflowHealth | null;
}

export interface Fact {
  fact: string;
  group_id: string;
  uuid: string;
  valid_at?: string | null;
  invalid_at?: string | null;
  expired_at?: string | null;
}

export function isHistorical(fact: Fact, now = Date.now()): boolean {
  return [fact.invalid_at, fact.expired_at].some(value =>
    typeof value === "string" && Number.isFinite(Date.parse(value)) && Date.parse(value) <= now);
}

export function isActive(fact: Fact, now = Date.now()): boolean {
  return !isHistorical(fact, now) && (!fact.valid_at ||
    (Number.isFinite(Date.parse(fact.valid_at)) && Date.parse(fact.valid_at) <= now));
}

function object(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid bridge response.");
  return value as Record<string, unknown>;
}

function call(port: number, token: string, path: "/v1/status" | "/v1/search", body?: object, signal?: AbortSignal): Promise<unknown> {
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return Promise.reject(new Error("Invalid port."));
  if (!/^[A-Za-z0-9_-]{32,256}$/.test(token)) return Promise.reject(new Error("Configure a valid bridge token."));
  const payload = body === undefined ? undefined : JSON.stringify(body);
  return new Promise((resolve, reject) => {
    const req = request({
      hostname: "127.0.0.1", port, path, method: payload ? "POST" : "GET",
      headers: { Authorization: "Bearer " + token, Accept: "application/json",
        ...(payload ? { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(payload) } : {}) },
      signal,
    }, res => {
      let size = 0;
      const chunks: Buffer[] = [];
      res.on("error", reject);
      res.on("data", (chunk: Buffer) => {
        size += chunk.length;
        if (size > 1024 * 1024) req.destroy(new Error("Response exceeds limit."));
        else chunks.push(chunk);
      });
      res.on("end", () => {
        if (res.statusCode !== 200) { reject(new Error("Bridge request failed (HTTP " + res.statusCode + ").")); return; }
        if (!res.headers["content-type"]?.startsWith("application/json")) { reject(new Error("Unexpected response type.")); return; }
        try { resolve(JSON.parse(Buffer.concat(chunks).toString("utf8"))); }
        catch { reject(new Error("Invalid response JSON.")); }
      });
    });
    const timer = window.setTimeout(() => req.destroy(new Error("Bridge request timed out.")), 25_000);
    req.on("close", () => window.clearTimeout(timer));
    req.on("error", reject);
    req.end(payload);
  });
}

export class BridgeClient {
  constructor(private readonly settings: Settings, private readonly token: string) {}

  async status(signal?: AbortSignal): Promise<Status> {
    const result = object(await call(this.settings.port, this.token, "/v1/status", undefined, signal));
    const caps = object(result.capabilities);
    if (result.version !== 1 || result.vault_id !== this.settings.vaultId ||
        !Array.isArray(result.groups) || !result.groups.every(x => typeof x === "string") ||
        typeof caps.search !== "boolean" || typeof caps.projection !== "boolean" || typeof caps.ingestion !== "boolean") {
      throw new Error("Bridge contract or vault identifier mismatch.");
    }
    let workflow: Status["workflow"];
    if (result.workflow !== undefined) workflow = null;
    if (result.workflow && typeof result.workflow === "object" && !Array.isArray(result.workflow)) {
      const { database, projection, ingestion } = object(result.workflow);
      if ((database === "healthy" || database === "unavailable") &&
          (projection === "enabled" || projection === "disabled" || projection === "unavailable") &&
          (ingestion === "running" || ingestion === "disabled" || ingestion === "unavailable")) {
        workflow = { database, projection, ingestion };
      }
    }
    return { version: 1, vault_id: this.settings.vaultId, groups: result.groups,
      capabilities: { search: caps.search, projection: caps.projection, ingestion: caps.ingestion }, workflow };
  }

  async search(group: string, query: string, activeOnly: boolean, signal?: AbortSignal):
    Promise<{ facts: Fact[]; candidateLimitReached: boolean }> {
    const response = object(await call(this.settings.port, this.token, "/v1/search",
      { vault_id: this.settings.vaultId, group_id: group, query, limit: 30, active_only: activeOnly }, signal));
    if (!Array.isArray(response.facts)) throw new Error("Invalid facts response.");
    const facts = response.facts.map(value => {
      const fact = object(value);
      if (typeof fact.fact !== "string" || typeof fact.uuid !== "string" || fact.group_id !== group) {
        throw new Error("Unexpected fact scope or format.");
      }
      for (const key of ["valid_at", "invalid_at", "expired_at"]) {
        const v = fact[key];
        if (v !== undefined && v !== null && (typeof v !== "string" || !Number.isFinite(Date.parse(v)))) {
          throw new Error("Invalid temporal metadata.");
        }
      }
      return fact as unknown as Fact;
    });
    const candidateLimitReached = activeOnly && (response.candidate_limit_reached === true ||
      (response.candidate_limit_reached === undefined && facts.length === 30));
    return { facts, candidateLimitReached };
  }
}
