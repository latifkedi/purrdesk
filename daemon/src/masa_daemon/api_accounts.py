"""W1-D: kullanıcının kendi LLM API anahtarı (hesap türü `tool = "api"`).

- Anahtar yalnız Windows Credential Manager'da (`credstore`); burada hiçbir yerde tutulmaz, loglanmaz, yanıta girmez
  (arayüze yalnız son 4 karakter).
- Sağlayıcı/adres/bütçe `masa.local.toml` [[accounts]] bloğunda; kullanım sayaçları ve durum (duraklat, onay) `data/api_usage.json`.
- Kullanım yalnız Masa üzerinden bildirilen çağrılardan (`api.record_usage`) yerel olarak sayılır; sağlayıcının kendi
  fatura/kullanım API'si kullanılmaz. Fiyat bilinmeyen modelde maliyet "bilinmiyor" (uydurulmaz).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import threading
import time
import ssl
import tomllib
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from masa_collectors.http import Http, HttpError, blocked_ip, check_url

from . import credstore
from . import protocol as p

LOG = logging.getLogger("masa.api")
WARN_PCT, OVER_PCT = 80.0, 100.0
KEEP_MONTHS = 6
PRICE_FILE = "tools/api_fiyat.toml"
TEST_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class Provider:
    label: str
    base_url: str  # boşsa hesabın base_url'i (custom)
    path: str  # en ucuz uç nokta: model listesi (OpenRouter'da anahtar bilgisi)
    auth: str  # bearer | anthropic | google


PROVIDERS: dict[str, Provider] = {
    "openai": Provider("OpenAI", "https://api.openai.com/v1", "/models", "bearer"),
    "anthropic": Provider("Anthropic", "https://api.anthropic.com/v1", "/models", "anthropic"),
    "gemini": Provider("Google Gemini", "https://generativelanguage.googleapis.com/v1beta", "/models", "google"),
    "openrouter": Provider("OpenRouter", "https://openrouter.ai/api/v1", "/key", "bearer"),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "/models", "bearer"),
    "mistral": Provider("Mistral", "https://api.mistral.ai/v1", "/models", "bearer"),
    "deepseek": Provider("DeepSeek", "https://api.deepseek.com", "/models", "bearer"),
    "custom": Provider("Özel (OpenAI uyumlu)", "", "/models", "bearer"),
}


class ApiBlocked(ValueError):
    """Hesap şu an istek yapamaz (duraklatılmış, onaysız, anahtarsız). `code`: ControlError kodu."""

    def __init__(self, msg: str, code: str = "bad_request") -> None:
        super().__init__(msg)
        self.code = code


def _local_host(host: str) -> bool:
    h = host.lower().rstrip(".")
    try:
        return blocked_ip(ipaddress.ip_address(h.split("%", 1)[0]))
    except ValueError:
        return h == "localhost" or h.endswith((".local", ".internal", ".lan")) or "." not in h


def validate_new(provider: str, base_url: str | None, budget: float | None) -> tuple[str, str, list[str]]:
    """Dönen: (sağlayıcı, temiz base_url, uyarılar). Hata → ValueError."""
    if provider not in PROVIDERS:
        raise ValueError(f"desteklenmeyen sağlayıcı: {provider!r}")
    if budget is not None and not 0 < budget <= 1_000_000:
        raise ValueError("aylık bütçe 0'dan büyük olmalı (boş = uyarısız)")
    if provider != "custom":
        return provider, "", []
    raw = (base_url or "").strip()
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("özel sağlayıcıda http(s):// ile başlayan geçerli bir adres gerekli")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("adres kullanıcı bilgisi, sorgu ya da parça içeremez")
    warns: list[str] = []
    if _local_host(parts.hostname):
        warns.append("Adres yerel ağa gidiyor. SSRF koruması nedeniyle Purrdesk bu adrese bağlantı denemesi yapmaz "
                     "ve anahtarı yerel ağa göndermez; hesap yine kaydedildi.")
    elif parts.scheme == "http":
        warns.append("Adres şifresiz http: anahtar ağda açık gider. https kullanman önerilir.")
    return provider, raw.rstrip("/"), warns


# --- fiyat tablosu ---

_price_cache: tuple[float, dict[str, dict[str, tuple[float, float]]]] | None = None


def load_prices(root: Path) -> dict[str, dict[str, tuple[float, float]]]:
    """`tools/api_fiyat.toml`: [sağlayıcı."model"] input/output (USD / 1M token). Bozuk girdi atlanır."""
    global _price_cache
    path = root / PRICE_FILE
    try:
        mt = path.stat().st_mtime
    except OSError:
        return {}
    if _price_cache and _price_cache[0] == mt:
        return _price_cache[1]
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict[str, tuple[float, float]]] = {}
    for prov, models in raw.items():
        if not isinstance(models, dict):
            continue
        for model, row in models.items():
            if isinstance(row, dict) and all(isinstance(row.get(k), (int, float)) and not isinstance(row.get(k), bool)
                                             and row[k] >= 0 for k in ("input", "output")):
                out.setdefault(prov, {})[model] = (float(row["input"]), float(row["output"]))
    _price_cache = (mt, out)
    return out


def price_for(prices: dict[str, dict[str, tuple[float, float]]], provider: str, model: str) -> tuple[float, float] | None:
    table = prices.get(provider) or {}
    if model in table:
        return table[model]
    best = max((k for k in table if model.startswith(k)), key=len, default=None)
    return table[best] if best else None


# --- durum deposu ---

def month_key(ms: int) -> str:
    return time.strftime("%Y-%m", time.localtime(ms / 1000))


class UsageStore:
    def __init__(self, path: Path, now_fn: Callable[[], int]) -> None:
        self.path, self.now_fn = path, now_fn
        self.lock = threading.RLock()
        self.data: dict[str, Any] = {"accounts": {}}
        self.loaded = False
        self._dropped: set[str] = set()  # dosya okunamazken silinen hesaplar: okununca düşülür
        self.load()

    def load(self) -> bool:
        """Dosya henüz okunamadıysa okur. Başka süreç dosyayı tutarken False: boş sayaç diskteki kaydı ezmez."""
        with self.lock:
            if self.loaded:
                return True
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not isinstance(raw.get("accounts"), dict):
                    raise ValueError("biçim")
                self.data = raw
            except FileNotFoundError:
                pass
            except OSError:
                LOG.warning("API kullanım dosyası şu an okunamıyor; sonra yeniden denenecek")
                return False
            except ValueError:
                try:
                    os.replace(self.path, self.path.with_name(self.path.name + ".bozuk"))
                except OSError:
                    return False
                LOG.warning("API kullanım dosyası bozuk; kopyası .bozuk olarak saklandı")
            for acc_id in self._dropped:
                self.data["accounts"].pop(acc_id, None)
            self.loaded = True
            return True

    def acc(self, acc_id: str) -> dict[str, Any]:
        if not self.load():
            raise OSError("kullanım dosyası şu an okunamıyor; biraz sonra tekrar deneyin")
        a = self.data["accounts"].setdefault(acc_id, {})
        a.setdefault("months", {})
        return a

    def save(self) -> None:
        for a in self.data["accounts"].values():
            for k in sorted(a.get("months", {}))[:-KEEP_MONTHS]:
                a["months"].pop(k, None)
        tmp = self.path.with_suffix(f".json.{os.getpid()}.tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)

    def drop(self, acc_id: str) -> None:
        with self.lock:
            if not self.load():
                self._dropped.add(acc_id)
            elif self.data["accounts"].pop(acc_id, None) is not None:
                self.save()


_store: UsageStore | None = None
_root: Path | None = None


def configure(data_dir: Path, root: Path, now_fn: Callable[[], int] | None = None) -> UsageStore:
    global _store, _root
    _store = UsageStore(data_dir / "api_usage.json", now_fn or (lambda: int(time.time() * 1000)))
    _root = root
    return _store


def store() -> UsageStore | None:
    return _store


def forget(acc_id: str) -> None:
    if _store is not None:
        _store.drop(acc_id)


def _budget_state(cost: float, budget: float | None) -> tuple[p.ApiBudgetState, float | None]:
    """Durum, gösterilen (1 ondalık) yüzdeden hesaplanır: ekranda %80,0 görünen hesap 'ok' kalmaz ve kayan nokta
    birikimi (9,9999999 / 10) %100 sınırını kaçırmaz (bütçe yönünde temkinli)."""
    if budget is None:
        return "none", None
    pct = round(cost / budget * 100, 1)
    return ("over" if pct >= OVER_PCT else "warn" if pct >= WARN_PCT else "ok"), pct


def info(acc: Any) -> p.ApiInfo:
    """Hesap özeti için tek kaynak (anahtar değeri DEĞİL, yalnız son 4 karakter)."""
    st = _store
    a: dict[str, Any] = {}
    if st is not None:
        with st.lock:
            st.load()
            a = json.loads(json.dumps(st.data["accounts"].get(acc.id, {})))
    m = a.get("months", {}).get(month_key(st.now_fn()) if st else "", {})
    cost = float(m.get("cost", 0.0))
    state, pct = _budget_state(cost, acc.budget_usd)
    hint = credstore.key_hint(acc.id)
    return p.ApiInfo(
        provider=acc.provider, base_url=acc.base_url or None, key_present=hint is not None, key_hint=hint or None,
        budget_usd=acc.budget_usd, month_cost_usd=round(cost, 6), month_calls=int(m.get("calls", 0)),
        month_input_tokens=int(m.get("in", 0)), month_output_tokens=int(m.get("out", 0)),
        unpriced_calls=int(m.get("unpriced", 0)), budget_state=state, budget_pct=pct,
        paused=bool(a.get("paused")), auto_pause=bool(a.get("auto_pause")), paid_ack=bool(a.get("paid_ack")),
        calls_total=int(a.get("calls", 0)), last_ok_at=a.get("last_ok"), last_error_at=a.get("last_err"),
        last_error=a.get("last_err_msg"))


def _need_store() -> UsageStore:
    if _store is None:
        raise ValueError("API kullanım deposu hazır değil")
    return _store


def _find(accounts: Any, acc_id: str) -> Any:
    for a in accounts:
        if a.id == acc_id and a.tool == "api":
            return a
    raise ValueError(f"API hesabı yok: {acc_id!r}")


def authorize(acc: Any) -> None:
    """Anahtarı kullanacak her işlemden önce: onaylı ve duraklatılmamış olmalı."""
    st = _need_store()
    with st.lock:
        a = st.acc(acc.id)
        if not a.get("paid_ack"):
            raise ApiBlocked("Bu anahtar ücretli; kullanım faturana yansır. Önce onay ver (Ayarlar > Hesaplar).")
        if a.get("paused"):
            raise ApiBlocked("Bu hesap duraklatıldı; yeni istek reddedilir. Hesaplar'dan tek tıkla açabilirsin.",
                             "limit_reached")


def set_paused(acc: Any, paused: bool) -> None:
    st = _need_store()
    with st.lock:
        st.acc(acc.id)["paused"] = paused
        st.save()


def ack_paid(acc: Any) -> None:
    st = _need_store()
    with st.lock:
        st.acc(acc.id)["paid_ack"] = True
        st.save()


def set_auto_pause(acc: Any, value: bool) -> None:
    st = _need_store()
    with st.lock:
        st.acc(acc.id)["auto_pause"] = value
        st.save()


def record_usage(acc: Any, model: str, tokens_in: int, tokens_out: int) -> tuple[float | None, p.ApiBudgetState]:
    """Masa üzerinden yapılan bir çağrının yerel sayımı. Fiyat yoksa maliyet None ('bilinmiyor') ve çağrı `unpriced`
    sayılır. %100'de `auto_pause` açıksa hesap duraklatılır.

    Çağrı zaten yapılmış olduğundan duraklatılmış/onaysız hesapta da ÖNCE sayılır (maliyet kaybolmasın), sonra
    ApiBlocked ile reddedilir: çağıran bundan sonraki isteği yapmamalı."""
    st = _need_store()
    blocked: ApiBlocked | None = None
    try:
        authorize(acc)
    except ApiBlocked as exc:
        blocked = exc
    prices = load_prices(_root) if _root is not None else {}
    pr = price_for(prices, acc.provider, model)
    cost = None if pr is None else (tokens_in * pr[0] + tokens_out * pr[1]) / 1_000_000
    now = st.now_fn()
    with st.lock:
        a = st.acc(acc.id)
        m = a["months"].setdefault(month_key(now), {"calls": 0, "in": 0, "out": 0, "cost": 0.0, "unpriced": 0})
        m["calls"] += 1
        m["in"] += tokens_in
        m["out"] += tokens_out
        if cost is None:
            m["unpriced"] += 1
        else:
            m["cost"] += cost
        a["calls"] = int(a.get("calls", 0)) + 1
        a["last_ok"] = now
        state, _ = _budget_state(m["cost"], acc.budget_usd)
        if state == "over" and a.get("auto_pause"):
            a["paused"] = True
        st.save()
    if blocked is not None:
        raise blocked
    return cost, state


def mark_result(acc_id: str, ok: bool, msg: str | None) -> None:
    st = _need_store()
    now = st.now_fn()
    with st.lock:
        a = st.acc(acc_id)
        a["last_ok" if ok else "last_err"] = now
        if not ok:
            a["last_err_msg"] = (msg or "")[:160]
        st.save()


def _headers(auth: str, key: str) -> dict[str, str]:
    if auth == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if auth == "google":
        return {"x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Anahtar taşıyan istekte yönlendirme izlenmez: urllib üstbilgiyi (Authorization/x-api-key) yeni adrese, hatta
    http'ye de taşırdı. None dönünce urllib 3xx'i HTTPError olarak verir."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def key_http() -> Http:
    h = Http(timeout=TEST_TIMEOUT_S, retries=0)
    h.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                                           _NoRedirect())
    return h


def test_connection(acc: Any, http: Any = None) -> tuple[bool, str, int]:
    """En ucuz uç nokta (model listesi), 10 sn zaman aşımı, SSRF süzgeci açık. Anahtar yalnız üstbilgide gider;
    hiçbir mesaja/loga girmez. Dönen: (başarılı, kısa Türkçe mesaj, gecikme ms)."""
    authorize(acc)
    try:
        key = credstore.load_key(acc.id)
    except credstore.CredStoreError as exc:
        return False, f"anahtar kasasına erişilemedi: {exc}", 0
    if not key:
        return False, "anahtar Credential Manager'da bulunamadı; hesabı silip yeniden ekle", 0
    prov = PROVIDERS[acc.provider]
    base = (prov.base_url or acc.base_url).rstrip("/")
    url = base + prov.path
    if not url.lower().startswith("https://"):
        return False, "anahtar yalnız https üzerinden gönderilir; bu adres https değil", 0
    t0 = time.monotonic()
    try:
        (http or key_http()).get_json(url, _headers(prov.auth, key), TEST_TIMEOUT_S)
        ok, msg = True, "bağlantı başarılı"
    except HttpError as exc:
        text = str(exc)
        if "özel/yerel" in text:
            msg = "adres yerel ağa gidiyor; SSRF koruması bağlantıyı engelledi"
        elif "HTTP 401" in text or "HTTP 403" in text:
            msg = "anahtar reddedildi (401/403)"
        elif re.match(r"HTTP 3\d\d", text):
            msg = "sağlayıcı başka adrese yönlendirdi; anahtar güvenlik için gönderilmedi (adresi denetle)"
        elif "HTTP 429" in text:
            msg = "sağlayıcı istek sınırı (429); anahtar geçerli olabilir"
        elif text.startswith("HTTP "):
            msg = text.split(" (", 1)[0]
        elif "geçersiz JSON" in text:
            msg = "yanıt JSON değil; adres doğru mu?"
        else:
            msg = "sağlayıcıya ulaşılamadı: " + text.split(" (", 1)[0][:80]
        ok = False
    ms = int((time.monotonic() - t0) * 1000)
    mark_result(acc.id, ok, msg)
    return ok, msg, ms


def register(hub: Any, cfg: Any, apply: Callable[[tuple[Any, ...]], Any], make_list: Callable[[Any], Any],
             run: Callable[..., Any]) -> None:
    """`account.add_api`, `api.*` komutları. `apply`/`make_list`/`run` account.* ile ortaktır (aynı yenileme yolu)."""
    import asyncio

    from . import accounts as accmod
    from .ws_control import ControlError

    def _acc(acc_id: str) -> Any:
        try:
            return _find(getattr(cfg, "accounts", ()), acc_id)
        except ValueError as exc:
            raise ControlError("not_found", str(exc)) from None

    async def guarded(fn: Any, *args: Any) -> Any:
        try:
            return await asyncio.to_thread(fn, *args)
        except ApiBlocked as exc:
            raise ControlError(exc.code, str(exc)) from None  # type: ignore[arg-type]
        except (ValueError, OSError) as exc:
            raise ControlError("bad_request", f"API hesabı: {exc}") from None

    async def add_api(params: p.ApiAddParams) -> p.ApiAddResult:
        acc_id, accounts, warns = await run("eklenemedi", accmod.add_api_account, cfg.root, params.provider,
                                            params.label, params.base_url, params.budget_usd, params.api_key)
        return p.ApiAddResult(account_id=acc_id, accounts=await apply(accounts), warnings=warns)

    async def test(params: p.AccountIdParams) -> p.ApiTestResult:
        acc = _acc(params.id)
        ok, msg, ms = await guarded(test_connection, acc)
        return p.ApiTestResult(ok=ok, message=msg, latency_ms=ms, accounts=await apply(cfg.accounts))

    async def set_budget(params: p.ApiBudgetParams) -> p.AccountList:
        acc = _acc(params.id)
        accounts = await run("bütçe kaydedilemedi", accmod.set_api_budget, cfg.root, params.id, params.budget_usd)
        if params.auto_pause is not None:
            await guarded(set_auto_pause, acc, params.auto_pause)
        return make_list(await apply(accounts))

    async def pause(params: p.ApiPausedParams) -> p.AccountList:
        await guarded(set_paused, _acc(params.id), params.paused)
        return make_list(await apply(cfg.accounts))

    async def ack(params: p.AccountIdParams) -> p.AccountList:
        await guarded(ack_paid, _acc(params.id))
        return make_list(await apply(cfg.accounts))

    async def usage(params: p.ApiUsageParams) -> p.ApiUsageResult:
        cost, state = await guarded(record_usage, _acc(params.id), params.model, params.input_tokens,
                                    params.output_tokens)
        return p.ApiUsageResult(cost_usd=cost, budget_state=state, accounts=await apply(cfg.accounts))

    hub.register("account.add_api", add_api)
    hub.register("api.test", test)
    hub.register("api.set_budget", set_budget)
    hub.register("api.set_paused", pause)
    hub.register("api.ack_paid", ack)
    hub.register("api.record_usage", usage)
