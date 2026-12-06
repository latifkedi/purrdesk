// W1-D: API anahtarı hesapları (tool="api") eylemleri. Anahtar yalnız `account.add_api` isteğinde gider; daemon
// Windows Credential Manager'a yazar, yanıtlarda ve durumda yalnız son 4 karakter döner.
import { client } from "../connection";
import type { ApiInfo } from "../../lib/protocol.gen";
import { useStore } from "../../lib/store";

export async function addApiAccount(p: {
  provider: ApiInfo["provider"]; label: string; apiKey: string; baseUrl: string; budgetUsd: number | null;
}): Promise<string[]> {
  const res = await client.request("account.add_api", {
    provider: p.provider, label: p.label.trim() || null, api_key: p.apiKey,
    base_url: p.provider === "custom" ? p.baseUrl.trim() || null : null, budget_usd: p.budgetUsd,
  });
  useStore.setState({ accounts: res.accounts });
  return res.warnings ?? [];
}

export async function testApiAccount(id: string): Promise<{ ok: boolean; message: string; latency_ms: number }> {
  const res = await client.request("api.test", { id });
  useStore.setState({ accounts: res.accounts });
  return res;
}

export async function setApiBudget(id: string, budgetUsd: number | null, autoPause: boolean | null): Promise<void> {
  const res = await client.request("api.set_budget", { id, budget_usd: budgetUsd, auto_pause: autoPause });
  useStore.setState({ accounts: res.accounts });
}

export async function setApiPaused(id: string, paused: boolean): Promise<void> {
  const res = await client.request("api.set_paused", { id, paused });
  useStore.setState({ accounts: res.accounts });
}

export async function ackApiPaid(id: string): Promise<void> {
  const res = await client.request("api.ack_paid", { id });
  useStore.setState({ accounts: res.accounts });
}
