"""Masa protokolü: tek kaynak (K14). Plan §4.3-§4.7.

JSON Schema ve TS türleri `tools/gen_protocol.py` ile buradan üretilir.
Alanlar snake_case; zamanlar Unix milisaniye (tam sayı); kimlikler metin.
"""

from typing import Annotated, Literal, Union

from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, JsonValue, create_model

PROTOCOL_VERSION = 1

Ms = Annotated[int, Field(ge=0)]
Id = Annotated[str, Field(min_length=1)]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]

ErrorCode = Literal[
    "bad_request", "unauthorized", "version_mismatch", "not_found",
    "forbidden_profile", "forbidden_cwd", "limit_reached", "internal",
    "forbidden_path", "busy",
    "locked", "approval_required", "corrupt", "confirm_required",  # W2-H kasa (confirm: kabuk onayı, denetim 1 K1)
]
AgentState = Literal[
    "starting", "running", "tool", "permission", "your_turn",
    "error", "ended", "interrupted", "unknown",
]
AgentEventKind = Literal[
    "session.start", "session.end", "prompt", "tool.start", "tool.end", "tool.error",
    "permission.request", "waiting.user", "turn.end", "turn.error",
    "subagent.start", "subagent.end", "compact",
]
Provider = Literal["claude", "antigravity", "codex", "opencode"]
# P33: kota değerinin kesinliği. official = sağlayıcının kendi alanı; measured = Masa'nın okuduğu önbellek/dosya;
# estimated = varsayım (ör. sıfırlanma geçti → 0). Kaynak yoksa değer null (bilinmiyor), asla 0 uydurulmaz.
QuotaCertainty = Literal["official", "measured", "estimated"]
EventSource = Literal["hook", "process", "session_file"]
Confidence = Literal["certain", "external"]
AttentionState = Literal["permission", "your_turn", "error"]
# Yalnız üst veri (araç adı, olay türü); prompt ve terminal içeriği girmez (§4.8).
Detail = dict[str, str | int | bool | None]


class M(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Empty(M):
    pass


class ErrorInfo(M):
    code: ErrorCode
    message: str
    message_code: str | None = None  # makine okunur ayrıntı kodu; arayüz TR/EN metni üretir
    message_params: dict[str, str] | None = None


# --- Varlıklar ---

class WorkerLine(M):
    text: str
    stale: bool


class Project(M):
    id: Id
    name: str
    status: str | None = None
    phase: str | None = None
    next_action: str | None = None
    folder: str | None = None
    updated: str | None = None
    workers: list[WorkerLine]
    description: str | None = None
    # W2 grup 2: kart notunun vault köküne göreli yolu ("/" ayraçlı, .md'siz; ör. "projeler/Masa/Masa").
    # Obsidian'da aç bununla tam notu açar (aynı adlı başka not karışmaz). Süzgeçten geçmeyen yol (ozel/, .depolar/,
    # "..", mutlak, denetim karakteri) gönderilmez: None.
    card_path: str | None = None


class SkippedCards(M):
    """Proje listesine giremeyen kart sayıları (yalnız sayı: ad, yol ya da içerik yok). E4 kartlar sayılmaz."""
    frontmatter: Annotated[int, Field(ge=0)] = 0  # baştaki --- bölümü yok ya da okunamıyor
    sensitivity: Annotated[int, Field(ge=0)] = 0  # sensitivity satırı yok ya da E0-E3 değil
    type: Annotated[int, Field(ge=0)] = 0  # type satırı yok
    id: Annotated[int, Field(ge=0)] = 0  # id satırı yok


class Handoff(M):
    active_goal: str | None = None
    last_step: str | None = None
    next_step: str | None = None
    open_question: str | None = None
    raw: str | None = None


class Worktree(M):
    id: Id
    path: str
    branch: str | None = None


class GitStatus(M):
    branch: str | None = None
    detached: bool
    ahead: Annotated[int, Field(ge=0)]
    behind: Annotated[int, Field(ge=0)]
    changed: Annotated[int, Field(ge=0)]
    worktrees: list[Worktree]


class ProjectDetail(M):
    project: Project
    handoff: Handoff | None = None
    decisions: list[str]
    git: GitStatus | None = None


class Terminal(M):
    id: Id
    launch_id: Id
    project_id: Id | None = None
    profile: str
    account_id: Id | None = None
    account_label: str | None = None
    worktree_id: Id | None = None
    limit_reached: bool = False
    # P27: "Mühürle ve kapat" durumu: waiting = ajan bitince istem yazılacak, sent = yazıldı (tur bekleniyor),
    # done = mühürlendi ve kapatıldı, timeout = süre doldu (terminal açık kaldı)
    seal: Literal["waiting", "sent", "done", "timeout"] | None = None
    # P30 (K21): gizli oturum: geçmiş dizinine girmez, geri yükleme düzenine başlık yazılmaz, MCP'den görünmez
    hidden: bool = False
    title: str
    # Yalnız kullanıcının terminal.rename ile verdiği ad (otomatik başlık istem içerebilir; bildirimde bu kullanılır)
    user_title: str | None = None
    # v0.3: tam temiz oturum başlığı (tooltip için; gizli/E4 oturumlarda None)
    title_full: str | None = None
    # v0.3: kabuk/terminal içinde çalışan canlı alt süreç var mı (boş kabuğu kapatma onayından ayırt etmek için)
    has_active_process: bool = False
    # Bu terminalde şu an çalışan ajan (süreç adından); oturumu henüz bilinmese de sohbet görünümü yazılabilir olur
    agent: Literal["claude", "codex"] | None = None
    cwd: str
    status: Literal["running", "exited"]
    exit_code: int | None = None
    started_at: Ms
    last_activity_at: Ms


class Agent(M):
    session_id: Id
    provider: Provider
    state: AgentState
    attention: bool
    confidence: Confidence
    project_id: Id | None = None
    terminal_id: Id | None = None
    desktop: bool = False  # P26: Claude Desktop oturumu (Masa dışı, kendi arayüzü var; dikkat istemez)
    subagents: Annotated[int, Field(ge=0)]
    error_reason: str | None = None
    # Tamamlanan ana tur sayısı (Stop). Sohbet istem kuyruğu yalnız bu artınca gönderir: durum titremesi tekrar göndertmez
    turns_done: Annotated[int, Field(ge=0)] = 0
    # P27: bağlam doluluğu (oturum jsonl'indeki son assistant kullanımı / model penceresi); okunamazsa yok.
    # context_approx: pencere bilinmiyor, 200k varsayıldı (arayüz '~' gösterir)
    context_pct: Annotated[float, Field(ge=0)] | None = None
    context_approx: bool = False
    started_at: Ms
    updated_at: Ms


class AttentionItem(M):
    session_id: Id
    state: AttentionState
    since: Ms
    project_id: Id | None = None
    terminal_id: Id | None = None


class Task(M):
    id: Id
    project: str
    title: str
    path: str | None = None
    model: str | None = None
    status: str
    started: str | None = None
    details: list[str] = Field(default_factory=list)  # katlanan ayrıntı: uzun metin, alt ajan satırları
    editable: bool = True  # yalnız tablo satırının durumu yazılabilir (vault.edit task.status)


class Limit(M):
    five_hour_pct: Annotated[float, Field(ge=0)] | None = None
    weekly_pct: Annotated[float, Field(ge=0)] | None = None
    five_hour_resets_at: Ms | None = None
    weekly_resets_at: Ms | None = None  # dosyada hesap adı yok: ölçümün hangi hesaba ait olduğu ancak bundan anlaşılır
    measured_at: Ms | None = None
    stale: bool
    certainty: QuotaCertainty = "measured"  # P33: limit.json yalnız bir ölçümdür, hesapsızdır


class AgentEvent(M):
    ts: Ms
    provider: Provider
    kind: AgentEventKind
    source: EventSource
    confidence: Confidence
    session_id: Id
    project_id: Id | None = None
    terminal_id: Id | None = None
    launch_id: Id | None = None
    detail: Detail


class ActivityItem(M):
    id: Id
    ts: Ms
    project_id: Id | None = None
    terminal_id: Id | None = None
    session_id: Id | None = None
    kind: AgentEventKind
    state_after: AgentState | None = None
    detail: Detail


class DataPanel(M):
    """F3-1: toplayıcı paneli (`data/panels/<ad>.json`). `data` panelin kendi şemasındadır (panels/<ad>/schema.json).
    `stale` yalnız bu paneli etkiler (Ö14). `problem`: panel.toml geçersiz (veri yok, kart sorunu gösterir)."""
    name: Id
    title: str
    privacy: str
    interval_s: Annotated[float, Field(ge=0)]
    stale_after_s: Annotated[float, Field(ge=0)]
    stale: bool = True
    generated_at: Ms | None = None
    last_error: str | None = None
    last_error_at: Ms | None = None
    problem: str | None = None
    data: JsonValue = None


class DataPanelList(M):
    panels: list[DataPanel]


class DataPanelGetParams(M):
    name: Id


class ProfileSummary(M):
    name: Id
    label: str
    # P24: profilin `requires` komutu PATH'te mi (ör. codex); gereksinim yoksa true
    available: bool = True
    # P34: profil MASA_FIRST_PROMPT ortam değişkenini ilk mesaj olarak okur (şablon ilk mesajı için)
    first_prompt: bool = False
    # 0.5.0: profil plan modunda çalışıyor (claude --permission-mode plan / agy --mode plan)
    plan_mode: bool = False


class AccountUsage(M):
    """P26: hesabın kendi `.claude.json` > `cachedUsageUtilization` önbelleğinden; uydurulmaz."""
    five_hour_pct: Annotated[float, Field(ge=0)] | None = None
    weekly_pct: Annotated[float, Field(ge=0)] | None = None
    five_hour_resets_at: Ms | None = None
    weekly_resets_at: Ms | None = None
    measured_at: Ms | None = None
    stale: bool = True
    # P33: pencere başına kesinlik (null = o pencere için değer yok). Eski sürümde yoktu: boşsa "measured" sayılır.
    five_hour_certainty: QuotaCertainty | None = None
    weekly_certainty: QuotaCertainty | None = None


class QuotaPool(M):
    """P33: ücretsiz API havuzunun tek göstergesi ([quota] pool_file); yapılandırma yoksa QuotaState.pool null."""
    label: str | None = None
    pct: Annotated[float, Field(ge=0, le=100)]
    measured_at: Ms | None = None
    certainty: QuotaCertainty = "measured"


class AgyQuota(M):
    """W1-D: Antigravity CLI günlüğünden (agy_quota.py). Yüzde YOK; yalnız sunucunun kota-doldu iletisi."""
    status: Literal["limit_reached", "reset_passed", "no_error_seen", "no_source"]
    last_error_at: Ms | None = None
    resets_at: Ms | None = None  # günlük anı + "Resets in" süresi
    last_activity_at: Ms | None = None  # en yeni günlük dosyasının değişme anı
    checked_at: Ms
    reason: str


class PoolStatus(M):
    """W1-D: havuz kaynağının dürüst durumu. reachable null = yoklama yapılmadı (dosya kaynağı ya da kaynak yok)."""
    source: Literal["file", "url", "none"]
    reachable: bool | None = None
    last_ok_at: Ms | None = None
    last_error_at: Ms | None = None
    requests: Annotated[int, Field(ge=0)] = 0  # Masa'nın bu oturumdaki yoklama sayısı
    reason: str


LocalUsageProvider = Literal["claude", "codex", "opencode"]
LocalUsageWindow = Literal["5h", "7d", "30d"]


class LocalUsage(M):
    """0.5.0 Fırsat #4: Claude/Codex/OpenCode yerel kullanım dosyalarından YALNIZ token, maliyet ve zaman damgası.
    Mesaj içeriği okunmaz. pct = penceredeki yerel token payı; cost_usd = fiyat tablosundan tahmin (yoksa None)."""
    provider: LocalUsageProvider
    window: LocalUsageWindow
    pct: Annotated[float, Field(ge=0, le=100)] | None = None
    cost_usd: Annotated[float, Field(ge=0)] | None = None
    tokens_in: Annotated[int, Field(ge=0)] = 0
    tokens_out: Annotated[int, Field(ge=0)] = 0
    certainty: QuotaCertainty = "measured"  # token'lar yerel dosyadan okundu
    cost_certainty: QuotaCertainty = "estimated"  # maliyet fiyat tablosundan tahmin
    measured_at: Ms | None = None


class QuotaLocalParams(M):
    refresh: bool = True  # true: yerel kullanımdan artımlı tarama yapar; false: son bilinen sonucu döner


class QuotaLocalResult(M):
    local_usage: list[LocalUsage] = []  # 0.5.0 Fırsat #4: birleşik yerel kullanım/maliyet satırları
    local_usage_note: str | None = None  # kaynak yoksa/okunamazsa dürüst neden (yol/içerik içermez)
    scanned_at: Ms | None = None


class QuotaState(M):
    """P33: Claude hesap kullanımı AccountUsage'da; burada yalnız Antigravity son kota hatası ve havuz göstergesi."""
    antigravity_last_error_at: Ms | None = None
    pool: QuotaPool | None = None
    # 24.11 paket D: `[quota] pool_file` tanımlı mı (pool null iken "kaynak yok" ile "dosya okunamadı"yı ayırır)
    pool_configured: bool = False
    antigravity: AgyQuota | None = None  # W1-D
    pool_status: PoolStatus | None = None  # W1-D
    local_usage: list[LocalUsage] = []  # 0.5.0 Fırsat #4: birleşik yerel kullanım/maliyet
    local_usage_note: str | None = None  # kaynak yoksa/okunamazsa dürüst neden


ApiBudgetState = Literal["none", "ok", "warn", "over"]
ApiProvider = Literal["openai", "anthropic", "gemini", "openrouter", "groq", "mistral", "deepseek", "custom"]


class ApiInfo(M):
    """W1-D: API hesabı özeti. Anahtarın kendisi ASLA yok; yalnız son 4 karakter. Kullanım yalnız Masa üzerinden
    bildirilen çağrıların yerel sayımıdır (sağlayıcının fatura/kullanım API'si okunmaz)."""
    provider: ApiProvider
    base_url: str | None
    key_present: bool
    key_hint: str | None
    budget_usd: Annotated[float, Field(gt=0)] | None
    month_cost_usd: Annotated[float, Field(ge=0)]
    month_calls: Annotated[int, Field(ge=0)]
    month_input_tokens: Annotated[int, Field(ge=0)]
    month_output_tokens: Annotated[int, Field(ge=0)]
    unpriced_calls: Annotated[int, Field(ge=0)]  # fiyat tablosunda olmayan model: maliyet bilinmiyor
    budget_state: ApiBudgetState
    budget_pct: Annotated[float, Field(ge=0)] | None
    paused: bool
    auto_pause: bool
    paid_ack: bool
    calls_total: Annotated[int, Field(ge=0)]
    last_ok_at: Ms | None
    last_error_at: Ms | None
    last_error: str | None


class AccountSummary(M):
    id: Id
    label: str
    tool: Literal["claude", "agy", "codex", "opencode", "api"]
    order: int = 0
    # P26: ortam değişkensiz hesap (aracın ev dizinini kullanır: ~/.claude, ~/.claude.json). "Varsayılan" DEĞİLDİR;
    # başlatma varsayılanı `launch_default`.
    uses_home_config: bool = False
    launch_default: bool = False  # P23: araç için başlatmada önce seçilen hesap (araç başına tam bir tane)
    # P23: yalnız kimlik dosyasının varlığından; null = bilinmiyor (ör. kimlik işletim sistemi kasasında olabilir)
    logged_in: bool | None = None
    email: str | None = None  # P26: yalnız e-posta alanı okunur; kimlik/token hiçbir zaman
    usage: AccountUsage | None = None
    api: ApiInfo | None = None  # W1-D: yalnız tool="api"


class AccountSwitch(M):
    """P26: limit dolunca sıradaki hesaba otomatik geçiş (masa.local.toml [account_switch])."""
    auto: bool = False
    threshold_pct: Annotated[int, Field(ge=1, le=100)] = 95
    caps: dict[str, Annotated[int, Field(ge=1, le=100)]] = Field(default_factory=dict)  # hesap başı tavan %


class RestoreItem(M):
    """P27: son düzendeki bir terminal. `key` eski terminal kimliğidir (düzen eşlemesi için)."""
    key: Id
    profile: str
    project_id: Id | None = None
    worktree_id: Id | None = None
    account_id: Id | None = None
    account_label: str | None = None
    title: str
    user_title: str | None = None
    cwd: str
    resume: bool = False  # Claude oturumu `--resume` ile sürdürülecek
    hidden: bool = False  # P30: gizli oturum (başlık kaydedilmez; yeniden açılınca yine gizli)
    problem: str | None = None  # açılamayacak (ör. proje klasörü yok)
    note: str | None = None  # açılır ama farkı var (ör. oturum dosyası yok, normal başlar)


class RestoreOffer(M):
    saved_at: Ms
    clean: bool  # temiz kapanışta mı kaydedildi (değilse çökme/elektrik sonrası son anlık görüntü)
    items: list[RestoreItem]


class RestoreFailure(M):
    key: Id
    reason: str


class RestoreOpened(M):
    key: Id
    terminal: Terminal
    note: str | None = None


class RestoreResult(M):
    opened: list[RestoreOpened]
    failed: list[RestoreFailure]
    layout: JsonValue = None  # eski kimlikler yeni terminal kimlikleriyle değiştirilmiş sekme düzeni


class RestoreChanged(M):
    offer: RestoreOffer | None = None


# U7: sistem bileşenleri (Asistan gibi daemon'un yan süreçleri). Yaşam döngüsü: components/manager.py
ComponentStatus = Literal["disabled", "stopped", "starting", "running", "crashed", "failed"]


class ComponentInfo(M):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    label: str = ""
    enabled: bool
    status: ComponentStatus
    mcp: bool = False  # bileşen MCP kapsamında (masa_bilesenler aracı yalnız açık+mcp bileşen varken görünür)
    port: Annotated[int, Field(ge=1, le=65535)] | None = None
    pid: Annotated[int, Field(ge=1)] | None = None
    restarts: Annotated[int, Field(ge=0)] = 0  # ardışık hızlı çökme sayacı
    started_at: Ms | None = None
    next_retry_at: Ms | None = None
    last_error: str = ""


class ComponentList(M):
    components: list[ComponentInfo]


class ComponentNameParams(M):
    name: Annotated[str, Field(min_length=1, max_length=64)]


class Snapshot(M):
    projects: list[Project]
    terminals: list[Terminal]
    agents: list[Agent]
    tasks: list[Task]
    limit: Limit | None = None
    attention: list[AttentionItem]
    settings: dict[str, JsonValue]
    vault_root: str = ""
    code_root: str = ""
    profiles: list[ProfileSummary] = Field(default_factory=list)
    accounts: list[AccountSummary] = Field(default_factory=list)
    account_switch: AccountSwitch | None = None
    safe_mode: bool = False
    restore: RestoreOffer | None = None
    panels: list[DataPanel] = Field(default_factory=list)  # F3-1
    quota: QuotaState | None = None
    components: list[ComponentInfo] = Field(default_factory=list)  # U7
    skipped_cards: SkippedCards | None = None  # alanı eksik olduğu için listede olmayan kartlar; yoksa None


class Health(M):
    ok: bool
    protocol_version: int
    daemon_version: str
    pid: Annotated[int, Field(ge=0)]


# --- Komut yükleri ---

class HelloParams(M):
    token: str
    protocol_version: int


class HelloResult(M):
    protocol_version: int
    daemon_version: str


class ProjectGetParams(M):
    project_id: Id


class TerminalOpenParams(M):
    project_id: Id | None = None  # yoksa vault kökü
    profile: Id
    worktree_id: Id | None = None  # arayüz yol yollamaz
    account_id: Id | None = None
    hidden: bool | None = None  # P30: None = varsayılan (klasör `ozel/` altındaysa gizli)


class TerminalCloseParams(M):
    id: Id
    force: bool


class TerminalRenameParams(M):
    id: Id
    title: Annotated[str, Field(min_length=1, max_length=80)]


class TerminalFocusParams(M):
    id: Id


SlashScope = Literal["project", "user"]  # project: terminalin klasöründe; user: hesabın ayar klasöründe


class SlashItem(M):
    """Kullanıcının kendi komutu ya da skill'i; dosyanın gövdesi gönderilmez."""
    cmd: str  # "/" ile başlar
    scope: SlashScope
    description: str = ""
    args: str = ""  # argüman ipucu; boş değilse komuttan sonra bir şey yazılır


class SlashItems(M):
    items: list[SlashItem]


class TerminalHiddenParams(M):
    """P30: gizli oturum anahtarı. Gizlenen oturumun geçmişteki turları silinir; açılınca yalnız yeni oturumlar
    dizine girer (gizlenmiş oturum gizli kalır)."""
    id: Id
    hidden: bool


class ActivityListParams(M):
    project_id: Id | None = None
    before: Ms | None = None
    limit: Annotated[int, Field(ge=1, le=500)]


class ActivityList(M):
    items: list[ActivityItem]


class SettingsValues(M):
    values: dict[str, JsonValue]


class SettingsSetParams(M):
    key: Id
    value: JsonValue


class InboxAppendParams(M):
    text: Annotated[str, Field(min_length=1, max_length=2000)]


class DaemonShutdownParams(M):
    kill_terminals: bool


class AccountAddParams(M):
    tool: Literal["claude", "agy", "codex", "opencode"]
    label: Annotated[str, Field(max_length=40)] | None = None


class AccountAddResult(M):
    account_id: Id
    accounts: list[AccountSummary]
    login_profile: Id  # giriş için açılacak terminal profili (hesabın ortamıyla)
    warnings: list[str] = Field(default_factory=list)  # ör. junction kurulamadı, kopyalandı


# Etiket sınırı (boş değil, ≤40, tekrar yok) daemon'da denetlenir: hata istek kimliğiyle dönsün.
class AccountRenameParams(M):
    id: Id
    label: str


class AccountIdParams(M):
    id: Id


class ApiAddParams(M):
    provider: ApiProvider
    label: Annotated[str, Field(max_length=40)] | None = None
    api_key: str  # kısıtsız: doğrulama hatası değeri yansıtmasın; kasaya yazılır, hiçbir yerde saklanmaz/yanıtlanmaz
    base_url: Annotated[str, Field(max_length=300)] | None = None
    budget_usd: Annotated[float, Field(gt=0)] | None = None


class ApiAddResult(M):
    account_id: Id
    accounts: list[AccountSummary]
    warnings: list[str] = Field(default_factory=list)


class ApiTestResult(M):
    ok: bool
    message: str
    latency_ms: Annotated[int, Field(ge=0)]
    accounts: list[AccountSummary]


class ApiBudgetParams(M):
    id: Id
    budget_usd: Annotated[float, Field(gt=0)] | None = None  # null = uyarısız
    auto_pause: bool | None = None  # %100'de otomatik duraklat (null = değiştirme)


class ApiPausedParams(M):
    id: Id
    paused: bool


class ApiUsageParams(M):
    id: Id
    model: Annotated[str, Field(min_length=1, max_length=120)]
    input_tokens: Annotated[int, Field(ge=0, le=100_000_000)]
    output_tokens: Annotated[int, Field(ge=0, le=100_000_000)]


class ApiUsageResult(M):
    cost_usd: Annotated[float, Field(ge=0)] | None = None  # null = fiyat bilinmiyor
    budget_state: ApiBudgetState
    accounts: list[AccountSummary]


class AccountList(M):
    accounts: list[AccountSummary]
    switch: AccountSwitch | None = None


class TerminalContinueParams(M):
    """P26: limit dolan terminali başka hesapta sürdür (oturum kopyası + --resume; olmazsa devir mesajı)."""
    id: Id
    account_id: Id | None = None  # yoksa daemon sıradaki uygun hesabı seçer


class TerminalSealParams(M):
    """P27: Mühürle ve kapat (yalnız Claude terminali) / vazgeç."""
    id: Id


# --- P29: oturum geçmişi ve arama ---

class HistorySnip(M):
    """Vurgulu parça: `hit` doğruysa arama terimine uyan bölüm (arayüz düz metin basar, HTML yok)."""
    text: str
    hit: bool


class HistoryHit(M):
    session_id: Id
    seq: Annotated[int, Field(ge=0)]
    ts: Ms | None = None
    title: str | None = None
    project: str | None = None
    account: str | None = None
    provider: str
    snippet: list[HistorySnip]


class HistorySearchParams(M):
    query: str
    project: str | None = None
    provider: str | None = None
    since: Ms | None = None
    until: Ms | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20


class HistorySearchResult(M):
    hits: list[HistoryHit]
    more: bool
    indexing: bool  # ilk dizin sürüyor: sonuçlar eksik olabilir


# 0.6.0 #13: yerel/deterministik oturum özeti (devir kartı). Gizli/özel oturumlar için üretilmez.
class SessionSummary(M):
    session_id: Id
    goal: str
    done: list[str]
    files: list[str]
    open_decision: str
    next_step: str
    turn_count: Annotated[int, Field(ge=0)]
    generated_at: Ms


class HistorySessionSummary(M):
    id: Id
    provider: str
    account: str | None = None
    project: str | None = None
    title: str | None = None
    turns: Annotated[int, Field(ge=0)]
    last_ctx_tokens: Annotated[int, Field(ge=0)] | None = None
    started: Ms | None = None
    ended: Ms | None = None
    summary: SessionSummary | None = None  # 0.6.0 #13: varsa saklı/devir kartı


class HistorySessionsParams(M):
    project: str | None = None
    provider: str | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 30


class HistorySessionList(M):
    sessions: list[HistorySessionSummary]
    more: bool
    indexing: bool


class HistoryTurn(M):
    seq: Annotated[int, Field(ge=0)]
    ts: Ms | None = None
    prompt: str
    tools: list[str]
    files: list[str]
    reply_head: str


class HistorySessionParams(M):
    id: Id


class HistorySessionDetail(M):
    session: HistorySessionSummary
    turns: list[HistoryTurn]


class HistoryContinueParams(M):
    id: Id


# --- 0.6.0 #14: küresel arama (tur / oturum / şablon / dosya / çalışma alanı) ---

SearchGlobalKind = Literal["turn", "session", "template", "file", "project"]


class SearchGlobalParams(M):
    query: Annotated[str, Field(min_length=1, max_length=512)]
    kind: SearchGlobalKind | None = None
    provider: Annotated[str, Field(max_length=128)] | None = None
    since: Ms | None = None
    until: Ms | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 30


class SearchGlobalResult(M):
    kind: SearchGlobalKind
    id: Id
    title: str
    subtitle: str | None = None
    snippet: list[HistorySnip]
    provider: str | None = None
    project: str | None = None
    account: str | None = None
    ts: Ms | None = None
    session_id: Id | None = None
    seq: Annotated[int, Field(ge=0)] | None = None
    origin: Literal["history", "archive"] | None = None  # tur sonucu: geçmiş dizini ya da sohbet arşivi


class SearchGlobalResponse(M):
    results: list[SearchGlobalResult]
    more: bool
    indexing: bool
    counts: dict[str, Annotated[int, Field(ge=0)]]


# --- 0.6.0 #13: oturum özeti ---

class SessionSummarizeParams(M):
    id: Id


class SessionSummaryGetParams(M):
    id: Id


class SessionSummaryResult(M):
    summary: SessionSummary


# --- 0.5.0: sohbet arşivi (sağlayıcıdan bağımsız tam kayıt + geriye dönük içe alma) ---

class SohbetIngestStats(M):
    files: Annotated[int, Field(ge=0)] = 0
    sessions: Annotated[int, Field(ge=0)] = 0
    messages: Annotated[int, Field(ge=0)] = 0
    bad: Annotated[int, Field(ge=0)] = 0
    unknown: Annotated[int, Field(ge=0)] = 0
    skipped_private: Annotated[int, Field(ge=0)] = 0
    removed: Annotated[int, Field(ge=0)] = 0
    opencode: Annotated[int, Field(ge=0)] = 0
    masa: Annotated[int, Field(ge=0)] = 0
    duration_ms: Annotated[int, Field(ge=0)] = 0


class SohbetProviderInfo(M):
    provider: str
    supported: bool
    sessions: Annotated[int, Field(ge=0)] = 0
    messages: Annotated[int, Field(ge=0)] = 0
    raw_bytes: Annotated[int, Field(ge=0)] = 0
    note: str | None = None


class SohbetDurum(M):
    enabled: bool
    indexing: bool
    paused: bool = False
    sessions: Annotated[int, Field(ge=0)] = 0
    messages: Annotated[int, Field(ge=0)] = 0
    raw_bytes: Annotated[int, Field(ge=0)] = 0
    db_bytes: Annotated[int, Field(ge=0)] = 0
    export_dir: str = ""
    last_ingest_at: Ms | None = None
    last_ingest: SohbetIngestStats | None = None
    retention_days: Annotated[int, Field(ge=0)] = 0
    max_gb: Annotated[float, Field(ge=0)] = 0.0
    providers: list[SohbetProviderInfo]


class SohbetListParams(M):
    query: Annotated[str, Field(max_length=512)] | None = None
    provider: Annotated[str, Field(max_length=128)] | None = None
    project: Annotated[str, Field(max_length=128)] | None = None
    since: Ms | None = None
    until: Ms | None = None
    order: Literal["newest", "oldest"] = "newest"
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 30


class SohbetSessionSummary(M):
    id: Id
    provider: str
    account_id: str | None = None
    project: str | None = None
    title: str | None = None
    started_at: Ms | None = None
    ended_at: Ms | None = None
    message_count: Annotated[int, Field(ge=0)] = 0
    tool_count: Annotated[int, Field(ge=0)] = 0
    tokens_input: Annotated[int, Field(ge=0)] = 0
    tokens_output: Annotated[int, Field(ge=0)] = 0
    cost_estimate: Annotated[float, Field(ge=0)] | None = None
    source_kind: str = "file"
    hidden: bool = False
    deleted: bool = False


class SohbetList(M):
    sessions: list[SohbetSessionSummary]
    more: bool
    indexing: bool


class SohbetAraParams(M):
    query: Annotated[str, Field(min_length=1, max_length=512)]
    provider: Annotated[str, Field(max_length=128)] | None = None
    project: Annotated[str, Field(max_length=128)] | None = None
    session_id: Annotated[str, Field(min_length=1, max_length=256)] | None = None
    since: Ms | None = None
    until: Ms | None = None
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20


class SohbetHit(M):
    session_id: Id
    idx: Annotated[int, Field(ge=0)]
    ts: Ms | None = None
    role: str
    kind: str
    title: str | None = None
    project: str | None = None
    provider: str
    account_id: str | None = None
    snippet: list[HistorySnip]


class SohbetAraResult(M):
    hits: list[SohbetHit]
    more: bool
    indexing: bool


class SohbetGetParams(M):
    id: Annotated[str, Field(min_length=1, max_length=256)]
    offset: Annotated[int, Field(ge=0, le=1000000)] = 0
    limit: Annotated[int, Field(ge=1, le=500)] = 200


class SohbetMessage(M):
    idx: Annotated[int, Field(ge=0)]
    role: str
    kind: Literal["text", "tool_call", "tool_result", "thinking"]
    ts: Ms | None = None
    text: str = ""
    tool_name: str | None = None
    tool_input_json: str | None = None
    tool_output_text: str | None = None
    tokens: Annotated[int, Field(ge=0)] | None = None


class SohbetSessionDetail(M):
    session: SohbetSessionSummary
    messages: list[SohbetMessage]
    total: Annotated[int, Field(ge=0)]
    more: bool
    truncated: bool = False  # tek mesaj bütçeyi aştığı için metin alanları kısaltıldı


class TerminalTranscriptParams(M):
    id: Id  # terminal
    provider: Literal["claude", "codex"]
    session_id: Annotated[str, Field(min_length=1, max_length=256)]
    offset: Annotated[int, Field(ge=0, le=10_000_000)] = 0
    limit: Annotated[int, Field(ge=1, le=500)] = 200


class TerminalTranscript(M):
    """Açık terminaldeki oturumun dökümü (arşivden değil, ajanın kendi dosyasından)."""
    found: bool  # dosya henüz yok: Claude Code ilk istemde açar
    private: bool = False  # özel klasördeki oturum: gösterilmez
    messages: list[SohbetMessage]
    total: Annotated[int, Field(ge=0)]
    more: bool


class SohbetSilParams(M):
    id: Annotated[str, Field(min_length=1, max_length=256)]


class SohbetSilResult(M):
    id: Id
    deleted: bool


class SohbetExportParams(M):
    id: Annotated[str, Field(min_length=1, max_length=256)]
    format: Literal["json", "markdown"] = "markdown"
    out_dir: Annotated[str, Field(max_length=4096)] = ""


class SohbetExportResult(M):
    path: str
    size: Annotated[int, Field(ge=0)]
    format: Literal["json", "markdown"]


class SohbetIngestParams(M):
    """id: yalnız bu oturumun dosyası okunur (açık sohbet görünümü); arşiv onu henüz tanımıyorsa hiçbir şey taranmaz."""
    full: bool = False
    id: Annotated[str, Field(min_length=1, max_length=256)] | None = None


class SohbetIngestResult(M):
    started: bool
    already_running: bool
    read: bool = False


# --- P30: önerili yazma (Ö12) ---

VaultEditKind = Literal["worker.remove", "task.status", "handoff.next_step"]


class VaultEditParams(M):
    """worker.remove: project_id + target (satır metni) · task.status: target (görev kimliği) + value (durum) ·
    handoff.next_step: project_id + value. Arayüz yol yollamaz; dosya daemon'da kimlikten bulunur."""
    kind: VaultEditKind
    project_id: Id | None = None
    target: Annotated[str, Field(max_length=400)] | None = None
    value: Annotated[str, Field(max_length=4000)] | None = None


class VaultDiffLine(M):
    op: Literal["ctx", "del", "add", "hunk"]
    text: str


class VaultProposal(M):
    kind: VaultEditKind
    path: str  # vault köküne göre (gösterim için)
    sha256: Sha256  # önerinin dayandığı dosya içeriği
    diff: list[VaultDiffLine]
    truncated: bool = False


class VaultApplyParams(M):
    kind: VaultEditKind
    project_id: Id | None = None
    target: Annotated[str, Field(max_length=400)] | None = None
    value: Annotated[str, Field(max_length=4000)] | None = None
    base_sha256: Sha256


class VaultApplyResult(M):
    status: Literal["written", "conflict", "unchanged"]
    sha256: Sha256  # dosyanın şu anki içeriği
    proposal: VaultProposal | None = None  # çakışmada güncel içerikle yeni öneri
    message: str | None = None


# --- P34: worktree görünümü ve başlatma şablonları ---

class WorktreeCommit(M):
    hash: str  # kısa
    subject: str
    ts: Ms  # Unix ms


class WorktreeInfo(M):
    id: Id  # yalnız git'in kendi listesinden türer (yol hash'i); istemci yol yollamaz
    path: str
    branch: str | None = None
    detached: bool
    is_main: bool
    missing: bool  # klasör diskte yok
    prunable: bool
    locked: bool
    lock_reason: str | None = None
    changed: int | None = None  # None = okunamadı (zaman aşımı/klasör yok)
    commit: WorktreeCommit | None = None
    merged: bool | None = None  # ana klasörün dalına birleşmiş mi; None = bilinmiyor
    terminals: list[Id]  # içinde çalışan (çıkmamış) Masa terminalleri
    removable: bool
    blocked_reason: str | None = None  # removable=false iken neden (gösterim için)


class WorktreeListParams(M):
    project_id: Id


class WorktreeList(M):
    project_id: Id
    available: bool  # false: git yok ya da klasör git deposu değil (bölüm gizlenir)
    items: list[WorktreeInfo]
    truncated: bool = False


class WorktreeRemoveParams(M):
    project_id: Id
    worktree_id: Id


class WorktreeRemoveResult(M):
    state: Literal["done", "running"] = "done"  # running: aynı isteği yineleyerek sonucu al
    removed: bool
    branch_deleted: bool
    message: str


class WorktreeBranchesParams(M):
    project_id: Id


class WorktreeBranches(M):
    project_id: Id
    branches: list[str]  # yerel dallar, en son commit'lenen önce
    default: str | None = None  # ana klasörün dalı; None = ayrık HEAD
    truncated: bool = False


class WorktreeCreateParams(M):
    """İstemci yol yollamaz; klasörü daemon hesaplar. Aynı istek sürerken yinelenirse yeni iş açmaz, süreni izler."""
    project_id: Id
    branch: Annotated[str, Field(min_length=1, max_length=200)]
    base: Annotated[str, Field(min_length=1, max_length=1024)] | None = None  # yerel dal; None = ana klasörün dalı
    link_deps: bool = False  # node_modules / .venv klasörlerini ana klasörden bağla (kopyalanmaz)
    copy_env: bool = False  # yok sayılan .env dosyalarını (ve .worktreeinclude'a uyanları) kopyala


WorktreeCreateReason = Literal[
    "bad_name", "exists", "conflict", "base_missing", "no_commits", "path_exists", "path_blocked", "limit",
    "timeout", "timeout_partial", "failed", "failed_partial",  # _partial: yarım kalan dal/klasör silinmedi
]


class WorktreeCreateResult(M):
    state: Literal["done", "running", "refused"]  # running: aynı isteği yineleyerek sonucu al
    worktree_id: Id | None = None
    path: str | None = None
    reason: WorktreeCreateReason | None = None
    detail: str | None = None  # git'in kendi hata satırı (gösterim için)
    linked: list[str] = Field(default_factory=list)  # bağlanan klasörler (köke göreli)
    link_skipped: list[str] = Field(default_factory=list)  # bulundu ama bağlanmadı
    copied: list[str] = Field(default_factory=list)  # kopyalanan yerel dosyalar (köke göreli)
    copy_skipped: list[str] = Field(default_factory=list)


class WorktreePruneParams(M):
    project_id: Id
    worktree_ids: Annotated[list[Id], Field(min_length=1, max_length=100)]  # kullanıcının onayladığı eksik kayıtlar


class WorktreePruneKept(M):
    """Onaylanan ama korunan kayıt. present: klasör duruyor ya da silindiği kesin değil (çıkarılabilir/ağ sürücüsü)."""
    worktree_id: Id
    branch: str | None = None
    reason: Literal["locked", "present", "terminal", "submodule", "unreachable", "staged", "unknown"]


class WorktreePruneResult(M):
    removed: Annotated[int, Field(ge=0)]
    kept: list[WorktreePruneKept]
    still_locked: bool = False  # korunan bir kaydın geçici kilidi kaldırılamadı


class WorktreeMergeParams(M):
    """Dalı ana klasörün dalına birleştirir. `base`: kullanıcının onay ekranında gördüğü ana dal; değiştiyse reddedilir."""
    project_id: Id
    worktree_id: Id
    base: Annotated[str, Field(min_length=1, max_length=1024)]
    # from_base: tersi; ana dalın yeni commit'leri worktree'nin dalına alınır (ana klasöre yazılmaz)
    direction: Literal["into_base", "from_base"] = "into_base"


WorktreeMergeReason = Literal[
    # main_*: birleştirmenin yazıldığı klasör (from_base'de worktree)
    "changed", "main_busy", "main_dirty", "dirty", "nothing", "conflict", "detached",
    "overwrite",  # izlenmeyen/yok sayılan dosyanın (files) üstüne yazacaktı
    "timeout", "timeout_partial", "failed", "failed_partial",  # _partial: yazılan klasör başladığı hâle dönmedi
]


class WorktreeMergeResult(M):
    state: Literal["done", "running", "refused"]  # running: aynı isteği yineleyerek sonucu al
    reason: WorktreeMergeReason | None = None
    detail: str | None = None  # git'in kendi hata satırı (gösterim için)
    commits: Annotated[int, Field(ge=0)] = 0
    files: list[str] = Field(default_factory=list)  # çakışan ya da üstüne yazılacak dosyalar


class WorktreeCommitParams(M):
    """`files`: kullanıcının onayladığı listedeki yollar; daemon'un gördüğü listeyle aynı değilse commit yapılmaz."""
    project_id: Id
    worktree_id: Id
    message: Annotated[str, Field(min_length=1, max_length=2000, pattern=r"^[^\x00]*[^\s\x00][^\x00]*$")]
    files: Annotated[list[Annotated[str, Field(min_length=1, max_length=4096)]], Field(min_length=1, max_length=500)]


WorktreeCommitReason = Literal[
    "changed", "nothing", "too_many", "unmerged", "busy", "detached", "identity", "locked", "timeout", "failed",
]


class WorktreeCommitResult(M):
    state: Literal["done", "running", "refused"]  # running: aynı isteği yineleyerek sonucu al
    reason: WorktreeCommitReason | None = None
    detail: str | None = None  # git'in (ya da kancanın) son satırı (gösterim için)
    files: Annotated[int, Field(ge=0)] = 0  # commit'lenen dosya sayısı


class WorktreeCheckParams(M):
    """Birleştirmeden önceki kontrol. run: `command`i worktree'de başlatır; status: süren ya da son koşu; stop: durdurur."""
    project_id: Id
    worktree_id: Id
    action: Literal["run", "status", "stop"] = "status"
    command: Annotated[str, Field(min_length=1, max_length=500, pattern=r"^[^\x00\r\n]*[^\s\x00][^\x00\r\n]*$")] | None = None


class WorktreeCheckResult(M):
    state: Literal["idle", "running", "done"]  # idle: bu oturumda hiç koşmadı
    command: str | None = None
    ok: bool = False
    exit_code: int | None = None
    timed_out: bool = False
    stopped: bool = False
    output: str = ""  # çıktının sonu (sırlar maskeli)
    duration_ms: Annotated[int, Field(ge=0)] = 0
    finished_at: int | None = None  # ms


# --- W2-W: worktree dal görünümü (salt okunur: ahead/behind, değişen dosyalar, diff) ---

WorktreeScope = Literal["work", "branch"]  # work: çalışma klasörü (HEAD'e göre); branch: tabandan bu yana commit'ler


class WorktreeViewItem(M):
    info: WorktreeInfo
    ahead: int | None = None  # tabana göre önde commit; None = hesaplanamadı (taban yok / zaman aşımı / klasör yok)
    behind: int | None = None
    fork_ts: Ms | None = None  # tabandan ayrıldığı noktanın commit zamanı
    conflicts: list[str] | None = None  # tabana birleşirse çakışacak dosyalar; [] = çakışmaz, None = hesaplanmadı


class WorktreeOverviewParams(M):
    project_id: Id
    refresh: bool = False  # true: kısa önbelleği atla


class WorktreeOverview(M):
    project_id: Id
    available: bool  # false: git yok / depo değil
    base_branch: str | None = None  # ana klasörün dalı (ayrık HEAD'de None)
    items: list[WorktreeViewItem]
    truncated: bool = False
    partial: bool = False  # süre sınırı: bazı satırların ahead/behind değeri hesaplanmadı
    generated_at: Ms = 0


class WorktreeFile(M):
    path: str
    status: str  # M A D T U ? (? = izlenmeyen)
    additions: int | None = None
    deletions: int | None = None
    binary: bool = False


class WorktreeFilesParams(M):
    project_id: Id
    worktree_id: Id
    scope: WorktreeScope = "work"


class WorktreeFiles(M):
    project_id: Id
    worktree_id: Id
    scope: WorktreeScope
    files: list[WorktreeFile]
    truncated: bool = False


class WorktreeDiffParams(M):
    project_id: Id
    worktree_id: Id
    scope: WorktreeScope = "work"
    path: Annotated[str, Field(min_length=1, max_length=4096)]  # daemon'un kendi dosya listesinde olmalı


class WorktreeDiff(M):
    path: str
    scope: WorktreeScope
    diff: str
    truncated: bool = False
    binary: bool = False


TemplateWhere = Literal["project", "chief"]
TemplateRole = Literal["plan", "uygula", "incele"]  # 0.5.0: rol etiketi (plan salt-okunur, uygula, incele)


class LaunchTemplate(M):
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    label: Annotated[str, Field(min_length=1, max_length=60)]
    label_en: Annotated[str, Field(max_length=60)] | None = None  # yerleşik şablonun İngilizce adı
    profile: Id
    where: TemplateWhere  # project: seçili projenin klasöründe; chief: şef klasöründe
    prompt: Annotated[str, Field(max_length=1500)] = ""  # ilk mesaj; {proje} {klasor} {yonetim} yer tutucuları
    prompt_en: Annotated[str, Field(max_length=1500)] | None = None  # yerleşik şablonun İngilizce istemi
    role: TemplateRole | None = None  # isteğe bağlı rol etiketi; eski istemciler alanı yok saymaz, göndermez
    builtin: bool = False  # masa.toml'dan gelir; silinemez


class TemplateList(M):
    items: list[LaunchTemplate]


class TemplateSaveParams(M):
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")] | None = None  # None = yeni
    label: Annotated[str, Field(min_length=1, max_length=60)]
    profile: Id
    where: TemplateWhere
    prompt: Annotated[str, Field(max_length=1500)] = ""
    role: TemplateRole | None = None


class TemplateDeleteParams(M):
    id: Id


class TemplateLaunchParams(M):
    template_id: Id
    project_id: Id | None = None  # where=project için zorunlu, chief için verilmez
    worktree_id: Id | None = None  # yalnız where=project: şablon projenin bu worktree'sinde açılır
    account_id: Id | None = None
    hidden: bool | None = None  # terminal.open ile aynı
    lang: Literal["tr", "en"] = "tr"  # yerleşik şablonun istemi (varsa) bu dilde gönderilir


# --- P32: kalıcı terminal kaydı (yalnız yazma kapsamlı token; read_token komutu yok) ---

TermlogStateName = Literal["ok", "disabled", "failed"]


class TermlogListParams(M):
    terminal_id: Id | None = None
    project_id: Id | None = None
    profile: Id | None = None


class TermlogRecording(M):
    terminal_id: Id
    project_id: Id | None = None
    profile: str
    cwd: str
    title: str
    started_ms: Ms
    last_ms: Ms
    segments: Annotated[int, Field(ge=0)]
    disk_bytes: Annotated[int, Field(ge=0)]
    live: bool


class TermlogList(M):
    state: TermlogStateName
    message: str | None = None
    dropped: Annotated[int, Field(ge=0)] = 0
    recordings: list[TermlogRecording]


class TermlogSegmentsParams(M):
    terminal_id: Id


class TermlogSegment(M):
    seq: Annotated[int, Field(ge=0)]
    start_ms: Ms
    end_ms: Ms
    disk_bytes: Annotated[int, Field(ge=0)]


class TermlogSegments(M):
    segments: list[TermlogSegment]


class TermlogReadParams(M):
    terminal_id: Id
    seq: Annotated[int, Field(ge=0)]
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=1048576)] = 262144


class TermlogChunk(M):
    data_b64: str
    offset: Annotated[int, Field(ge=0)]
    next_offset: Annotated[int, Field(ge=0)] | None = None
    total: Annotated[int, Field(ge=0)]


class TermlogSearchParams(M):
    query: Annotated[str, Field(min_length=1, max_length=200)]
    terminal_id: Id | None = None
    project_id: Id | None = None
    profile: Id | None = None
    limit: Annotated[int, Field(ge=1, le=200)] = 50


class TermlogHit(M):
    terminal_id: Id
    seq: Annotated[int, Field(ge=0)]
    start_ms: Ms
    line: str


class TermlogSearchResult(M):
    hits: list[TermlogHit]


class TermlogState(M):
    state: TermlogStateName
    message: str | None = None
    dropped: Annotated[int, Field(ge=0)] = 0


# komut -> (istek yükü, yanıt yükü)
COMMANDS: dict[str, tuple[type[M], type[M]]] = {
    "hello": (HelloParams, HelloResult),
    "snapshot": (Empty, Snapshot),
    "project.get": (ProjectGetParams, ProjectDetail),
    "terminal.open": (TerminalOpenParams, Terminal),
    "terminal.close": (TerminalCloseParams, Empty),
    "terminal.rename": (TerminalRenameParams, Terminal),
    "terminal.focus": (TerminalFocusParams, Empty),
    "activity.list": (ActivityListParams, ActivityList),
    "settings.get": (Empty, SettingsValues),
    "settings.set": (SettingsSetParams, Empty),
    "inbox.append": (InboxAppendParams, Empty),
    "account.add": (AccountAddParams, AccountAddResult),
    "account.list": (Empty, AccountList),
    "account.remove": (AccountIdParams, AccountList),
    "account.rename": (AccountRenameParams, AccountList),
    "account.set_default": (AccountIdParams, AccountList),
    "account.set_switch": (AccountSwitch, AccountList),
    "account.add_api": (ApiAddParams, ApiAddResult),
    "api.test": (AccountIdParams, ApiTestResult),
    "api.set_budget": (ApiBudgetParams, AccountList),
    "api.set_paused": (ApiPausedParams, AccountList),
    "api.ack_paid": (AccountIdParams, AccountList),
    "api.record_usage": (ApiUsageParams, ApiUsageResult),
    "quota.local": (QuotaLocalParams, QuotaLocalResult),
    "terminal.continue": (TerminalContinueParams, Terminal),
    "terminal.seal": (TerminalSealParams, Terminal),
    "terminal.seal_cancel": (TerminalSealParams, Terminal),
    "terminal.set_hidden": (TerminalHiddenParams, Terminal),
    "terminal.commands": (TerminalFocusParams, SlashItems),
    "terminal.transcript": (TerminalTranscriptParams, TerminalTranscript),
    "restore.run": (Empty, RestoreResult),
    "restore.dismiss": (Empty, Empty),
    "history.search": (HistorySearchParams, HistorySearchResult),
    "history.sessions": (HistorySessionsParams, HistorySessionList),
    "history.session": (HistorySessionParams, HistorySessionDetail),
    "history.continue": (HistoryContinueParams, Terminal),
    "search.global": (SearchGlobalParams, SearchGlobalResponse),
    "session.summarize": (SessionSummarizeParams, SessionSummaryResult),
    "session.summary.get": (SessionSummaryGetParams, SessionSummaryResult),
    "sohbet.durum": (Empty, SohbetDurum),
    "sohbet.list": (SohbetListParams, SohbetList),
    "sohbet.ara": (SohbetAraParams, SohbetAraResult),
    "sohbet.get": (SohbetGetParams, SohbetSessionDetail),
    "sohbet.sil": (SohbetSilParams, SohbetSilResult),
    "sohbet.export": (SohbetExportParams, SohbetExportResult),
    "sohbet.ingest": (SohbetIngestParams, SohbetIngestResult),
    "worktree.list": (WorktreeListParams, WorktreeList),
    "worktree.remove": (WorktreeRemoveParams, WorktreeRemoveResult),
    "worktree.branches": (WorktreeBranchesParams, WorktreeBranches),
    "worktree.create": (WorktreeCreateParams, WorktreeCreateResult),
    "worktree.prune": (WorktreePruneParams, WorktreePruneResult),
    "worktree.merge": (WorktreeMergeParams, WorktreeMergeResult),
    "worktree.commit": (WorktreeCommitParams, WorktreeCommitResult),
    "worktree.check": (WorktreeCheckParams, WorktreeCheckResult),
    "worktree.overview": (WorktreeOverviewParams, WorktreeOverview),
    "worktree.files": (WorktreeFilesParams, WorktreeFiles),
    "worktree.diff": (WorktreeDiffParams, WorktreeDiff),
    "template.list": (Empty, TemplateList),
    "template.save": (TemplateSaveParams, TemplateList),
    "template.delete": (TemplateDeleteParams, TemplateList),
    "template.launch": (TemplateLaunchParams, Terminal),


    "termlog.list": (TermlogListParams, TermlogList),
    "termlog.segments": (TermlogSegmentsParams, TermlogSegments),
    "termlog.read": (TermlogReadParams, TermlogChunk),
    "termlog.search": (TermlogSearchParams, TermlogSearchResult),
    "vault.propose": (VaultEditParams, VaultProposal),
    "vault.apply": (VaultApplyParams, VaultApplyResult),
    "daemon.shutdown": (DaemonShutdownParams, Empty),
}


# --- Olay yükleri ---

class ProjectsChanged(M):
    projects: list[Project]
    skipped_cards: SkippedCards | None = None


class TerminalExited(M):
    id: Id
    exit_code: int | None = None


class AttentionChanged(M):
    items: list[AttentionItem]


class TasksChanged(M):
    tasks: list[Task]


EVENTS: dict[str, type[M]] = {
    "projects.changed": ProjectsChanged,
    "project.updated": ProjectDetail,
    "terminal.opened": Terminal,
    "terminal.exited": TerminalExited,
    "terminal.updated": Terminal,
    "agent.updated": Agent,
    "attention.changed": AttentionChanged,
    "tasks.changed": TasksChanged,
    "limit.updated": Limit,
    "quota.updated": QuotaState,
    "accounts.changed": AccountList,
    "activity.appended": ActivityItem,
    "restore.changed": RestoreChanged,
    "termlog.state": TermlogState,
    "component.changed": ComponentInfo,
}


# F3-1: toplayıcı panelleri (ayrı blok: Faz 2 paketleriyle birleştirme kolay olsun)
COMMANDS.update({
    "panel.list": (Empty, DataPanelList),
    "panel.get": (DataPanelGetParams, DataPanel),
})
EVENTS["panel.updated"] = DataPanel


# K4: ilk açılış kurulumu (Claude Code / Antigravity)
SetupTarget = Literal["claude", "agy", "obsidian"]  # obsidian yalnız setup.install hedefi (durum listesinde yok)
SetupToolTarget = Literal["claude", "agy"]  # durum listesindeki ajan araçları
SetupState = Literal["yok", "kurulu", "eski", "dogrulanamadi"]  # dogrulanamadi: dosya var, --version yanıt vermedi
SetupPhase = Literal["hazirlaniyor", "kuruluyor", "dogrulaniyor", "bitti", "hata", "atlandi-ag", "iptal"]

# U3: vault kipi ve sihirbaz modelleri
VaultMode = Literal["yeni_iskelet", "taninan_vault", "taninmayan_dolu"]


class VaultInspectResult(M):
    path: str
    mode: VaultMode
    is_onedrive: bool = False
    onedrive_warning: str | None = None
    onedrive_code: str | None = None
    onedrive_params: dict[str, str] | None = None
    file_count: int = 0
    can_write: bool = True
    subfolder_suggested: str | None = None
    has_skills: bool = False


class ProjectSuggestion(M):
    id: str
    name: str
    code_path: str
    rel_code_path: str
    has_git: bool = True
    default_branch: str | None = "master"
    already_in_vault: bool = False
    selected: bool = True


WizardStep = Literal["dil", "hitap", "vault", "kod", "araclar", "profil", "tamam"]
SkillProfile = Literal["minimal", "yazilim", "web", "oyun"]
WizardToolTarget = Literal["claude", "agy", "codex", "opencode", "gemini", "obsidian"]


class WizardToolStatus(M):
    target: WizardToolTarget
    state: SetupState
    version: str | None = None
    path: str | None = None
    manual_url: str


class WizardState(M):
    current_step: WizardStep = "dil"
    lang: str = "tr"
    user_name: str = ""
    vault_root: str = ""
    vault_mode: VaultMode | None = None
    code_root: str = ""
    project_suggestions: list[ProjectSuggestion] = Field(default_factory=list)
    selected_tools: list[str] = Field(default_factory=lambda: ["claude", "agy"])
    detected_tools: list[WizardToolStatus] = Field(default_factory=list)
    skill_profile: SkillProfile = "yazilim"
    completed: bool = False
    # saha(a): vault seçilmeden tamamlanmış, henüz hiçbir vault'a aktarılmamış Tanışma cevabı var (metin taşımaz)
    tanisma_bekliyor: bool = False


class SetupInspectVaultParams(M):
    path: str


class SetupScanCodeParams(M):
    code_root: str
    vault_root: str | None = None


class SetupScanCodeResult(M):
    projects: list[ProjectSuggestion]


class SetupWizardSubmitParams(M):
    lang: str = "tr"
    user_name: str = ""
    vault_root: str
    use_subfolder: bool = False
    code_root: str | None = None
    projects: list[ProjectSuggestion] = Field(default_factory=list)
    selected_tools: list[str] = Field(default_factory=list)
    skill_profile: SkillProfile = "yazilim"
    link_instructions: bool = False  # U4: seçili araçların global talimat dosyalarına Masa bloğu ekle (kullanıcı onayı)
    # karar 26.11 23:00: Claude hesaplarının settings.json'una ozel/.depolar/data token+kasa deny bloğu (kullanıcı onayı;
    # tam yalıtım değildir). Sunucu varsayılanı kapalı: yalnız sihirbazdaki işaretli kutuyla gelir.
    agent_isolation: bool = False
    # saha(a): bekleyen Tanışma cevaplarını mevcut (tanınan) vault'a da yaz. Yalnız açık kullanıcı onayıyla; yalnız
    # profil notu (elle yazılmışsa korunur) ve ozel/tanisma-cevaplari.md (eskisi yedeklenir). Yeni iskelette zaten yazılır.
    tanisma_aktar: bool = False


class SetupToolStatus(M):
    target: SetupToolTarget
    state: SetupState
    version: str | None = None
    path: str | None = None
    note: str | None = None  # kısa Türkçe ileti (bilinmeyen kodda yedek)
    note_code: str | None = None
    note_params: dict[str, str] | None = None
    manual_url: str


class SetupProgress(M):
    target: SetupTarget
    phase: SetupPhase
    message: str | None = None  # kısa Türkçe ileti (komut çıktısı değil; bilinmeyen kodda yedek)
    message_code: str | None = None
    message_params: dict[str, str] | None = None


class SetupConfigStatus(M):
    """Yapılandırma sağlığı: vault/kod klasörü var mı, hesap tanımlı mı, yerel ayar dosyası var mı."""
    vault_root: str
    vault_ok: bool
    code_root: str
    code_ok: bool
    accounts: int
    local_file: bool
    restart_needed: bool = False  # setup.configure yazdı; değerler Masa yeniden açılınca geçerli


class SetupStatus(M):
    tools: list[SetupToolStatus]
    config: SetupConfigStatus | None = None
    busy: SetupTarget | None = None
    last: list[SetupProgress] = Field(default_factory=list)  # hedef başına son ilerleme


class SetupInstallParams(M):
    target: SetupTarget


class SetupConfigureParams(M):
    vault_root: str
    code_root: str | None = None


COMMANDS.update({
    "setup.status": (Empty, SetupStatus),
    "setup.install": (SetupInstallParams, SetupStatus),
    "setup.cancel": (Empty, SetupStatus),
    "setup.configure": (SetupConfigureParams, SetupStatus),
    "setup.inspect_vault": (SetupInspectVaultParams, VaultInspectResult),
    "setup.scan_code_projects": (SetupScanCodeParams, SetupScanCodeResult),
    "setup.wizard_status": (Empty, WizardState),
    "setup.wizard_submit": (SetupWizardSubmitParams, SetupStatus),
})
EVENTS["setup.progress"] = SetupProgress


# v0.4 P3: Tanışma Sihirbazı (50 genel soru TR+EN, yerel taslak, E3/E4 ayrımı).
# Cevap metinleri repr=False; daemon loglarına ve activity_events tablosuna yazılmaz.
TanismaLang = Literal["tr", "en"]
TanismaMode = Literal["hizli", "tam"]
TanismaStatus = Literal["baslamadi", "devam_ediyor", "tamamlandi", "reddedildi"]
TanismaQuestionType = Literal["text", "textarea", "single", "multi"]
TanismaAnswerMap = dict[Annotated[str, Field(max_length=64)], Annotated[str, Field(max_length=65536)]]


class TanismaCategory(M):
    id: Id
    title: str
    description: str
    hassas_e4: bool = False


class TanismaQuestion(M):
    id: Id
    kategori: Id
    tip: TanismaQuestionType
    hizli: bool = False
    hassas_e4: bool = False
    soru: str
    ipucu: str = ""
    secenekler: list[str] = Field(default_factory=list)


class TanismaState(M):
    status: TanismaStatus = "baslamadi"
    lang: TanismaLang = "tr"
    mode: TanismaMode = "hizli"
    current_index: Annotated[int, Field(ge=0, le=50)] = 0
    answers: TanismaAnswerMap = Field(default_factory=dict, repr=False)
    skipped: list[str] = Field(default_factory=list)
    answered_count: Annotated[int, Field(ge=0)] = 0
    total_count: Annotated[int, Field(ge=0)] = 50
    quick_count: Annotated[int, Field(ge=0)] = 6
    vault_ready: bool = False
    vault_synced: bool = False
    profile_rel_path: str = "00-ozet/Beni tanı.md"
    private_rel_path: str = "ozel/tanisma-cevaplari.md"
    profile_protected: bool = False
    updated_at: str | None = None
    completed_at: str | None = None
    dismissed_at: str | None = None
    # DPAPI çalışmadı: hassas (E4) cevaplar şifrelenemedi; yenisi diske yazılmadı, eski düz metin cevaplar korundu
    e4_uyari: bool = False


class TanismaGetParams(M):
    lang: TanismaLang | None = None


class TanismaGetResult(M):
    state: TanismaState
    categories: list[TanismaCategory]
    questions: list[TanismaQuestion]
    profile_preview: str = Field(default="", repr=False)


class TanismaSaveDraftParams(M):
    lang: TanismaLang | None = None
    mode: TanismaMode | None = None
    current_index: Annotated[int, Field(ge=0, le=50)] | None = None
    answers: TanismaAnswerMap | None = Field(default=None, repr=False)
    skipped: Annotated[list[Id], Field(max_length=64)] | None = None


class TanismaSaveDraftResult(M):
    state: TanismaState
    profile_preview: str = Field(default="", repr=False)


class TanismaFinishParams(M):
    lang: TanismaLang | None = None
    mode: TanismaMode | None = None
    answers: TanismaAnswerMap | None = Field(default=None, repr=False)
    skipped: Annotated[list[Id], Field(max_length=64)] | None = None


class TanismaFinishResult(M):
    state: TanismaState
    profile_written: bool = False
    private_written: bool = False
    profile_protected: bool = False
    profile_preview: str = Field(default="", repr=False)
    message: str = ""


class TanismaDismissParams(M):
    reason: Annotated[str, Field(max_length=120)] | None = None


class TanismaDismissResult(M):
    state: TanismaState


COMMANDS.update({
    "tanisma.get": (TanismaGetParams, TanismaGetResult),
    "tanisma.save_draft": (TanismaSaveDraftParams, TanismaSaveDraftResult),
    "tanisma.finish": (TanismaFinishParams, TanismaFinishResult),
    "tanisma.dismiss": (TanismaDismissParams, TanismaDismissResult),
})


# v0.4 P4: Veri Kaynakları Rehberi (13 kaynak TR+EN) ve yerel ayrıştırıcılar (`icerial.*`).
# Önizleme içeriği repr=False; daemon loglarına veya activity_events'e yazılmaz.
IcerialLang = Literal["tr", "en"]
IcerialSourceId = Literal[
    "google_takeout",
    "apple_privacy",
    "whatsapp",
    "bookmarks",
    "youtube",
    "meta",
    "x_twitter",
    "microsoft",
    "spotify",
    "telegram",
    "discord",
    "netflix",
    "linkedin",
]
IcerialDifficulty = Literal["kolay", "orta", "zor"]
IcerialSensitivity = Literal["E3", "E4"]
IcerialTargetDir = Literal["03-kaynaklar", "ozel"]


class IcerialGuideSource(M):
    id: IcerialSourceId
    name: str
    official_url: str
    secondary_urls: list[str] = Field(default_factory=list)
    expected_duration: str
    formats: list[str]
    file_structure: str
    best_data: str
    difficulty: IcerialDifficulty
    steps: list[str]
    privacy_note: str
    has_parser: bool
    default_sensitivity: IcerialSensitivity
    default_target_dir: IcerialTargetDir


class IcerialSourcesParams(M):
    lang: IcerialLang | None = None


class IcerialSourcesResult(M):
    lang: IcerialLang
    sources: list[IcerialGuideSource]
    raw_data_dir: str
    vault_ready: bool
    vault_mode: VaultMode | None = None


class IcerialOptionItem(M):
    id: str
    label: str
    count: Annotated[int, Field(ge=0)]


class IcerialPreviewParams(M):
    source_id: IcerialSourceId
    file_path: Annotated[str, Field(min_length=1, max_length=1024)]
    lang: IcerialLang | None = None
    raw_data_dir: Annotated[str, Field(max_length=1024)] | None = None
    selected_sender: Annotated[str, Field(max_length=200)] | None = None
    selected_chat: Annotated[str, Field(max_length=200)] | None = None
    include_messages: bool = False


class IcerialPreviewResult(M):
    source_id: IcerialSourceId
    lang: IcerialLang
    file_name: str
    file_size_bytes: Annotated[int, Field(ge=0)]
    content_sha256: str
    has_parser: bool
    sensitivity: IcerialSensitivity
    allow_external_ai: bool = False
    target_vault_rel: str
    raw_data_dir: str
    vault_ready: bool
    vault_mode: VaultMode | None = None
    already_imported: bool = False
    item_count: Annotated[int, Field(ge=0)] = 0
    stats: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    available_senders: list[IcerialOptionItem] = Field(default_factory=list)
    available_chats: list[IcerialOptionItem] = Field(default_factory=list)
    markdown_preview: str = Field(default="", repr=False)


class IcerialCommitParams(M):
    source_id: IcerialSourceId
    file_path: Annotated[str, Field(min_length=1, max_length=1024)]
    lang: IcerialLang | None = None
    raw_data_dir: Annotated[str, Field(max_length=1024)] | None = None
    selected_sender: Annotated[str, Field(max_length=200)] | None = None
    selected_chat: Annotated[str, Field(max_length=200)] | None = None
    include_messages: bool = False
    write_to_vault: bool = True
    confirm_vault_write: bool = False


class IcerialCommitResult(M):
    source_id: IcerialSourceId
    content_sha256: str
    raw_archive_path: str
    manifest_path: str
    raw_copied: bool
    vault_note_rel: str | None = None
    vault_written: bool
    duplicate: bool = False
    sensitivity: IcerialSensitivity
    message: str


COMMANDS.update({
    "icerial.sources": (IcerialSourcesParams, IcerialSourcesResult),
    "icerial.preview": (IcerialPreviewParams, IcerialPreviewResult),
    "icerial.commit": (IcerialCommitParams, IcerialCommitResult),
})


# P48/P49: dahili tarayıcı ve gezinme kaydı (şartname §3.1). Yalnız sözleşme: işleyiciler daemon/browser.py'de (Yazıcı 1).
BROWSER_URL_MAX = 2048
BROWSER_TITLE_MAX = 512  # daemon 160 karaktere keser (G8d); sınır yalnız aşırı yüklere karşı
BROWSER_TEXT_MAX = 12288  # "Ajanla paylaş" görünür metin sınırı (12 KB, G10)
BROWSER_HOST_MAX = 253
BROWSER_CHAIN_MAX = 20
BROWSER_EXCLUSIONS_MAX = 200


def _http_url_only(v: str) -> str:
    """G3: yalnız http/https; userinfo (user:pass@), boşluk ve kontrol karakteri yok."""
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError("url boşluk/kontrol karakteri içeremez")
    try:
        parts = urlsplit(v)
        port = parts.port  # noqa: F841 - geçersiz port ValueError verir
    except ValueError as e:
        raise ValueError("geçersiz url") from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("yalnız http/https ve alan adı olan url kabul edilir")
    if "@" in parts.netloc:
        raise ValueError("url userinfo içeremez")
    return v


def _optional_http_url(v: str) -> str:
    return v if v == "" else _http_url_only(v)


BrowserUrl = Annotated[str, Field(min_length=1, max_length=BROWSER_URL_MAX, pattern=r"^https?://"),
                       AfterValidator(_http_url_only)]
# page.share: kapatırken (shared=False) url/başlık/metin boş olabilir
BrowserOptUrl = Annotated[str, Field(max_length=BROWSER_URL_MAX), AfterValidator(_optional_http_url)]
BrowserTitle = Annotated[str, Field(max_length=BROWSER_TITLE_MAX)]
BrowserHost = Annotated[str, Field(min_length=1, max_length=BROWSER_HOST_MAX)]
BrowserPageId = Annotated[str, Field(min_length=1, max_length=64)]
BrowserVisitReason = Literal["ok", "incognito", "excluded", "auth_path", "invalid_url", "rate_limited", "path_policy"]


class BrowserVisit(M):
    id: int
    url: str  # sorgu ve fragment soyulmuş temiz http(s)://host[:port]/path
    host: str  # IDNA/ASCII küçük harf normalize alan adı
    title: str
    visited_at: Ms
    duration_ms: Ms


class BrowserVisitRecordParams(M):
    visit_id: Annotated[int, Field(ge=1)] | None = None
    url: BrowserUrl
    title: BrowserTitle = ""
    visited_at: Ms | None = None
    duration_ms: Ms = 0
    incognito: bool = False
    page_id: BrowserPageId | None = None
    redirect_chain: Annotated[list[BrowserUrl], Field(max_length=BROWSER_CHAIN_MAX)] = Field(default_factory=list)


class BrowserVisitRecordResult(M):
    recorded: bool
    visit: BrowserVisit | None = None
    reason: BrowserVisitReason = "ok"


class BrowserVisitRecentParams(M):
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    host: BrowserHost | None = None


class BrowserVisitList(M):
    visits: list[BrowserVisit]


class BrowserVisitSearchParams(M):
    query: Annotated[str, Field(min_length=1, max_length=256)]
    host: BrowserHost | None = None
    since: Ms | None = None
    until: Ms | None = None
    limit: Annotated[int, Field(ge=1, le=100)] = 20


class BrowserVisitHit(M):
    visit: BrowserVisit
    snippet: list[HistorySnip]


class BrowserVisitSearchResult(M):
    hits: list[BrowserVisitHit]


class BrowserVisitClearParams(M):
    visit_id: Annotated[int, Field(ge=1)] | None = None
    host: BrowserHost | None = None
    all: bool = False


class BrowserExclusions(M):
    defaults: list[str]
    custom: list[str]


class BrowserExclusionsSetParams(M):
    custom: Annotated[list[BrowserHost], Field(max_length=BROWSER_EXCLUSIONS_MAX)]


class BrowserPageShareParams(M):
    page_id: BrowserPageId
    shared: bool
    url: BrowserOptUrl = ""
    title: BrowserTitle = ""
    text: Annotated[str, Field(max_length=BROWSER_TEXT_MAX)] = ""
    incognito: bool = False
    has_password_field: bool = False


class BrowserOpenTab(M):
    page_id: BrowserPageId
    url: BrowserOptUrl = ""
    title: BrowserTitle = ""
    active: bool = False
    has_password_field: bool = False


class BrowserTabsSyncParams(M):
    tabs: Annotated[list[BrowserOpenTab], Field(max_length=20)]


class BrowserSharedPage(M):
    page_id: Id
    url: str
    host: str
    title: str
    shared_at: Ms
    expires_at: Ms
    text: str


class BrowserSharedList(M):
    pages: list[BrowserSharedPage]


BrowserAgentAction = Literal[
    "tabs", "navigate", "snapshot", "click", "type", "scroll", "wait", "screenshot", "back", "key", "batch",
]
BrowserAgentRef = Annotated[str, Field(pattern=r"^e[1-9][0-9]{0,3}$")]


class BrowserAgentStep(M):
    """Tek çağrıda yapılan adımlardan biri (`batch`)."""
    action: Literal["click", "type", "key", "scroll", "wait", "hover"]
    ref: BrowserAgentRef | None = None
    text: Annotated[str, Field(max_length=2000)] = ""
    delta_y: Annotated[int, Field(ge=-10000, le=10000)] = 0
    wait_ms: Annotated[int, Field(ge=50, le=10000)] = 500
    submit: bool = False


class BrowserAgentExecParams(M):
    action: BrowserAgentAction
    page_id: BrowserPageId | None = None
    url: BrowserOptUrl = ""
    new_tab: bool = False
    ref: BrowserAgentRef | None = None
    text: Annotated[str, Field(max_length=2000)] = ""
    delta_y: Annotated[int, Field(ge=-10000, le=10000)] = 0
    wait_ms: Annotated[int, Field(ge=50, le=10000)] = 500
    submit: bool = False  # type: yazdıktan sonra Enter
    snapshot: bool = False  # işlemden sonra sayfa özetini de döndür
    steps: Annotated[list[BrowserAgentStep], Field(max_length=25)] = Field(default_factory=list)


class BrowserAgentExecResult(M):
    ok: bool
    page_id: str | None = None
    url: str = ""
    host: str = ""
    title: str = ""
    snapshot: str = ""
    image_b64: str = ""
    tabs: list[BrowserOpenTab] = Field(default_factory=list)
    message: str = ""


class BrowserAgentPrompt(M):
    request_id: Id
    action: BrowserAgentAction
    page_id: BrowserPageId | None = None
    url: BrowserOptUrl = ""
    new_tab: bool = False
    ref: BrowserAgentRef | None = None
    text: Annotated[str, Field(max_length=2000)] = ""
    delta_y: Annotated[int, Field(ge=-10000, le=10000)] = 0
    wait_ms: Annotated[int, Field(ge=50, le=10000)] = 500
    submit: bool = False  # type: yazdıktan sonra Enter
    snapshot: bool = False  # işlemden sonra sayfa özetini de döndür
    steps: Annotated[list[BrowserAgentStep], Field(max_length=25)] = Field(default_factory=list)


class BrowserAgentReplyParams(M):
    request_id: Id
    ok: bool
    page_id: str | None = None
    url: str = ""
    title: str = ""
    snapshot: Annotated[str, Field(max_length=20000)] = ""
    image_b64: Annotated[str, Field(max_length=3_000_000)] = ""
    message: Annotated[str, Field(max_length=400)] = ""
    pending: bool = False  # kullanıcıya soruldu: yanıt için süre uzar, sonuç ayrıca gelir


class BrowserAgentStopParams(M):
    reason: Annotated[str, Field(max_length=200)] = "kullanıcı durdurdu (Esc)"
    paused: bool | None = None  # True: Durdur (Devam et'e kadar her tarayıcı yolu kapalı) · False: Devam et · None: yalnız iptal


# Yetki: read_token yalnız recent/search/exclusions.get/page.shared/agent.exec çağırabilir (auth.READ_COMMANDS).
COMMANDS.update({
    "browser.visit.record": (BrowserVisitRecordParams, BrowserVisitRecordResult),
    "browser.visit.recent": (BrowserVisitRecentParams, BrowserVisitList),
    "browser.visit.search": (BrowserVisitSearchParams, BrowserVisitSearchResult),
    "browser.visit.clear": (BrowserVisitClearParams, Empty),
    "browser.exclusions.get": (Empty, BrowserExclusions),
    "browser.exclusions.set": (BrowserExclusionsSetParams, BrowserExclusions),
    "browser.page.share": (BrowserPageShareParams, Empty),
    "browser.page.shared": (Empty, BrowserSharedList),
    "browser.tabs.sync": (BrowserTabsSyncParams, Empty),
    "browser.agent.exec": (BrowserAgentExecParams, BrowserAgentExecResult),
    "browser.agent.reply": (BrowserAgentReplyParams, Empty),
    "browser.agent.stop": (BrowserAgentStopParams, Empty),
})
EVENTS["browser.agent.request"] = BrowserAgentPrompt


# U7: bileşen yuvası. Terminallere dokunmaz; emergency_stop yalnız bileşen süreçlerini öldürür.
COMMANDS.update({
    "component.list": (Empty, ComponentList),
    "component.start": (ComponentNameParams, ComponentInfo),
    "component.stop": (ComponentNameParams, ComponentInfo),
    "component.restart": (ComponentNameParams, ComponentInfo),
    "component.emergency_stop": (Empty, ComponentList),
})



# W2-H: Masa'nın şifreli kasası. Şifre, not ve TOTP hiçbir yanıtta/olayda yer almaz; yalnız meta döner.
# Salt-okuma (MCP) token'ı yalnız kasa.status ve kasa.lookup çağırabilir (auth.READ_COMMANDS).
KasaPassword = Annotated[str, Field(min_length=1, max_length=1024, repr=False)]
KasaEntryId = Annotated[str, Field(pattern=r"^[0-9a-f]{1,64}$")]
KasaSite = Annotated[str, Field(min_length=1, max_length=300)]
KasaPath = Annotated[str, Field(min_length=1, max_length=1024)]
KasaIdle = Annotated[int, Field(ge=1, le=240)]
KasaClipSeconds = Annotated[int, Field(ge=5, le=120)]
# Denetim 1 K1: kabuğun (Tauri) kullanıcı hareketinden sonra isimli borudan aldığı tek kullanımlık onay belirteci
KasaGrant = Annotated[str, Field(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class KasaStatus(M):
    exists: bool
    unlocked: bool
    entry_count: Annotated[int, Field(ge=0)] | None = None
    remembered: bool = False  # bu PC'de DPAPI ile hatırlanan kilit var
    idle_minutes: KasaIdle = 15
    clipboard_seconds: KasaClipSeconds = 20
    locks_at: Ms | None = None
    retry_after_ms: Ms = 0  # yanlış parola gecikmesi
    recovered: bool = False  # ana dosya bozuktu, yedekten açıldı
    rollback: bool = False  # açılan içerik bu PC'de bilinen son sürümden eski (geri alınmış olabilir)
    source_pending: bool = False  # içe aktarılan kaynak dosya henüz silinmedi


class KasaSetupParams(M):
    password: KasaPassword
    idle_minutes: KasaIdle = 15
    grant: KasaGrant | None = None


class KasaGrantParams(M):
    grant: KasaGrant | None = None


class KasaUnlockParams(M):
    password: KasaPassword
    remember: bool = False


class KasaChangePasswordParams(M):
    old_password: KasaPassword
    new_password: KasaPassword


class KasaSettingsParams(M):
    idle_minutes: KasaIdle | None = None
    clipboard_seconds: KasaClipSeconds | None = None
    grant: KasaGrant | None = None


class KasaListParams(M):
    query: Annotated[str, Field(max_length=128)] = ""
    limit: Annotated[int, Field(ge=1, le=5000)] = 1000
    grant: KasaGrant | None = None  # O4: kabuktan sessiz belirteç (eylem "list", hedef "")


class KasaEntry(M):
    id: KasaEntryId
    name: str
    host: str
    username: str
    folder: str = ""
    site: str  # onay anahtarı: alan adı ya da "kayit:<id>"
    approved: bool
    has_totp: bool = False
    has_notes: bool = False
    url_count: Annotated[int, Field(ge=0)] = 0
    custom_field_count: Annotated[int, Field(ge=0)] = 0
    source: str = ""
    updated_at: Ms = 0


class KasaApproval(M):
    site: str
    approved_at: Ms


class KasaEntryList(M):
    entries: list[KasaEntry]
    total: Annotated[int, Field(ge=0)]
    approvals: list[KasaApproval]


class KasaLookupParams(M):
    host: BrowserHost


class KasaLookupResult(M):
    locked: bool
    exists: bool | None  # kilitliyken bilinmez
    names: list[str]


class KasaEntryIdParams(M):
    id: KasaEntryId
    grant: KasaGrant | None = None


class KasaCopyParams(M):
    id: KasaEntryId
    field: Literal["password", "username"] = "password"
    grant: KasaGrant | None = None


class KasaCopyResult(M):
    field: Literal["password", "username"]
    site: str
    clear_after_s: KasaClipSeconds


class KasaSiteParams(M):
    site: KasaSite
    grant: KasaGrant | None = None  # yalnız kasa.approve ister; kasa.revoke yetki azaltır, istemez


KasaImportFormat = Literal[
    "auto", "bitwarden_json", "bitwarden_encrypted_json", "bitwarden_csv",
    "1password_1pux", "1password_csv", "chrome_csv",
]


class KasaImportParams(M):
    path: KasaPath
    format: KasaImportFormat = "auto"
    export_password: Annotated[str, Field(max_length=1024)] | None = Field(default=None, repr=False)
    grant: KasaGrant | None = None  # O4: kabuk onayı (eylem "import", hedef = path aynen)


class KasaImportResult(M):
    added: Annotated[int, Field(ge=0)]
    duplicates: Annotated[int, Field(ge=0)]
    skipped_non_login: Annotated[int, Field(ge=0)]
    skipped_invalid: Annotated[int, Field(ge=0)]
    total: Annotated[int, Field(ge=0)]
    can_delete_source: bool
    detected_format: str = ""
    secure_delete_hint: str = ""


class KasaPathParams(M):
    path: KasaPath


class KasaFillCandidatesParams(M):
    url: BrowserUrl


class KasaFillCandidate(M):
    id: KasaEntryId
    name: str
    username: str
    host: str
    site: str
    exact_host: bool


class KasaFillCandidatesResult(M):
    locked: bool
    https: bool
    has_entry: bool = False
    registrable_host: str | None = None
    candidates: list[KasaFillCandidate]


class KasaFillRequestParams(M):
    page_id: BrowserPageId | None = None
    query: Annotated[str, Field(max_length=128)] = ""


class KasaFillRequestResult(M):
    status: Literal["pending_user_confirm", "locked", "no_match", "no_https_page"]
    page_id: str | None = None
    site: str | None = None
    entry_name: str | None = None


class KasaFillPrompt(M):
    request_id: Id
    page_id: BrowserPageId
    entry_id: KasaEntryId
    entry_name: str
    username: str
    entry_host: str
    site: str
    page_host: str


COMMANDS.update({
    "kasa.status": (Empty, KasaStatus),
    "kasa.setup": (KasaSetupParams, KasaStatus),
    "kasa.unlock": (KasaUnlockParams, KasaStatus),
    "kasa.unlock_remembered": (KasaGrantParams, KasaStatus),
    "kasa.forget_device": (Empty, KasaStatus),
    "kasa.lock": (Empty, KasaStatus),
    "kasa.settings": (KasaSettingsParams, KasaStatus),
    "kasa.change_password": (KasaChangePasswordParams, KasaStatus),
    "kasa.list": (KasaListParams, KasaEntryList),
    "kasa.lookup": (KasaLookupParams, KasaLookupResult),
    "kasa.copy": (KasaCopyParams, KasaCopyResult),
    "kasa.approve": (KasaSiteParams, Empty),
    "kasa.revoke": (KasaSiteParams, Empty),
    "kasa.delete": (KasaEntryIdParams, Empty),
    "kasa.import": (KasaImportParams, KasaImportResult),
    "kasa.import.delete_source": (KasaPathParams, Empty),
    "kasa.fill.candidates": (KasaFillCandidatesParams, KasaFillCandidatesResult),
    "kasa.fill.request": (KasaFillRequestParams, KasaFillRequestResult),
})
EVENTS["kasa.changed"] = KasaStatus
EVENTS["kasa.fill.requested"] = KasaFillPrompt



# Dış araçlar (fastsh, Obscura, pmd): algı, fastsh MCP bağla/ayır (önce kuru çalıştırma), başsız sayfa okuma, PDF.
ExternalToolName = Literal["fastsh", "obscura", "pmd"]
ExternalToolState = Literal["yok", "kurulu", "eski", "dogrulanamadi", "yol_hatali"]
FastshAgent = Literal["claude-code", "antigravity"]
FastshLinkState = Literal["bagli", "bagli_degil", "ajan_yok", "bilinmiyor"]
ARAC_SUMMARY_MAX = 8000
ARAC_FETCH_MAX = 20000


class ExternalTool(M):
    name: ExternalToolName
    label: str
    state: ExternalToolState
    version: str | None = None
    path: str | None = None
    url: str
    min_version: str | None = None


class FastshLink(M):
    agent: FastshAgent
    label: str
    state: FastshLinkState


class ExternalToolList(M):
    tools: list[ExternalTool]
    fastsh_links: list[FastshLink] = Field(default_factory=list)
    fastsh_detach_scoped: bool = False  # fastsh `uninstall --only` destekliyor mu (yoksa ayırma tüm ajanlardan)
    headless_read_enabled: bool = False  # ayar: ajan Obscura ile sayfa okuyabilir (varsayılan kapalı)
    obscura_serve: bool = False  # [araclar] obscura_serve: "obscura" bileşeni tanımlı
    pmd_style_custom: bool = False  # [araclar] pmd_stil verilmiş ve dosya var
    export_dir: str = ""  # PDF dışa aktarma için önerilen klasör


class FastshPlanParams(M):
    agent: FastshAgent
    action: Literal["bagla", "ayir"]


class FastshPlan(M):
    plan_id: Annotated[str, Field(min_length=1, max_length=64)]
    agent: FastshAgent
    action: Literal["bagla", "ayir"]
    summary: Annotated[str, Field(max_length=ARAC_SUMMARY_MAX)]
    all_agents: bool  # True: fastsh bu işlemi tüm ajanlara uygular (uninstall --only yok)
    expires_at: Ms


class FastshApplyParams(M):
    plan_id: Annotated[str, Field(min_length=1, max_length=64)]


class FastshApplyResult(M):
    ok: bool
    summary: Annotated[str, Field(max_length=ARAC_SUMMARY_MAX)]
    tools: ExternalToolList


class ObscuraStatus(M):
    available: bool
    enabled: bool


class ObscuraFetchParams(M):
    url: Annotated[str, Field(min_length=1, max_length=2048)]
    format: Literal["text", "markdown"] = "text"


class ObscuraFetchResult(M):
    url: str
    host: str
    text: Annotated[str, Field(max_length=ARAC_FETCH_MAX)]
    truncated: bool


# MCP köprüsü (0.5.0): Masa MCP sunucusunu ajan ayar dosyalarına bağla/ayır (plan + onay).
McpAgent = Literal["claude", "agy", "codex", "opencode"]
McpDurumTuru = Literal["bagli", "bagli_degil", "bayat", "bozuk"]
McpHedefId = Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")]


class McpHedef(M):
    id: McpHedefId
    agent: McpAgent
    etiket: Annotated[str, Field(max_length=160)]
    hesap: Annotated[str, Field(max_length=64)]  # "ana" ya da hesap/profil kimliği
    yol: Annotated[str, Field(max_length=1024)]
    durum: McpDurumTuru
    neden: Annotated[str, Field(max_length=300)] = ""
    deneysel: bool = False  # Codex: biçim bu makinede doğrulanmadı


class McpDurum(M):
    hedefler: list[McpHedef]


class McpPlanParams(M):
    hedef: McpHedefId  # yalnız allowlist'teki hedef kimliği; yol parametresi yok
    action: Literal["bagla", "ayir"]


class McpPlan(M):
    plan_id: Annotated[str, Field(min_length=1, max_length=64)]
    hedef: McpHedefId
    agent: McpAgent
    etiket: Annotated[str, Field(max_length=160)]
    action: Literal["bagla", "ayir"]
    summary: Annotated[str, Field(max_length=ARAC_SUMMARY_MAX)]
    deneysel: bool
    expires_at: Ms


class McpApplyParams(M):
    plan_id: Annotated[str, Field(min_length=1, max_length=64)]


class McpRemoveParams(M):
    plan_id: Annotated[str, Field(min_length=1, max_length=64)]  # yalnız ayir planı; onaysız kaldırma yok


class McpApplyResult(M):
    ok: bool
    summary: Annotated[str, Field(max_length=ARAC_SUMMARY_MAX)]
    durum: McpDurum


# Dış MCP sunucuları (0.6.0 #11): Masa'nın stdio / yerel SSE MCP sunucularına güvenli istemci kaydı.
McpExternalId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
McpExternalTransport = Literal["stdio", "sse"]
McpExternalStatus = Literal["ok", "error", "timeout", "disabled"]
McpExternalArg = Annotated[str, Field(max_length=4096)]
McpExternalEnvKey = Annotated[str, Field(max_length=128)]


class McpExternalServer(M):
    id: McpExternalId
    name: Annotated[str, Field(min_length=1, max_length=64)]
    transport: McpExternalTransport
    command: Annotated[str, Field(max_length=260)] = ""
    args: Annotated[list[McpExternalArg], Field(max_length=64)] = Field(default_factory=list)
    url: Annotated[str, Field(max_length=1024)] = ""
    enabled: bool = True
    allowed_tools: Annotated[list[Annotated[str, Field(min_length=1, max_length=128)]], Field(max_length=500)] = Field(default_factory=list)
    env_keys: Annotated[list[McpExternalEnvKey], Field(max_length=64)] = Field(default_factory=list)


class McpExternalList(M):
    servers: list[McpExternalServer]


class McpExternalAddParams(M):
    name: Annotated[str, Field(min_length=1, max_length=64)]
    transport: McpExternalTransport = "stdio"
    command: Annotated[str, Field(max_length=260)] = ""
    args: Annotated[list[McpExternalArg], Field(max_length=64)] = Field(default_factory=list)
    url: Annotated[str, Field(max_length=1024)] = ""
    enabled: bool = True
    allowed_tools: Annotated[list[Annotated[str, Field(min_length=1, max_length=128)]], Field(max_length=500)] = Field(default_factory=list)
    env_keys: Annotated[list[McpExternalEnvKey], Field(max_length=64)] = Field(default_factory=list)


class McpExternalRemoveParams(M):
    id: McpExternalId


class McpExternalTestParams(M):
    id: McpExternalId


class McpExternalTestResult(M):
    id: McpExternalId
    ok: bool
    status: McpExternalStatus
    message: Annotated[str, Field(max_length=300)] = ""
    duration_ms: Annotated[int, Field(ge=0)] = 0
    server_name: Annotated[str, Field(max_length=128)] = ""
    protocol_version: Annotated[str, Field(max_length=32)] = ""
    tool_count: Annotated[int, Field(ge=0)] = 0


class McpExternalTool(M):
    name: Annotated[str, Field(min_length=1, max_length=128)]
    description: Annotated[str, Field(max_length=1000)] = ""
    allowed: bool = False
    input_schema: dict[str, JsonValue] = Field(default_factory=dict)


class McpExternalToolsParams(M):
    id: McpExternalId


class McpExternalToolsResult(M):
    id: McpExternalId
    tools: list[McpExternalTool]
    server_name: Annotated[str, Field(max_length=128)] = ""
    protocol_version: Annotated[str, Field(max_length=32)] = ""
    truncated: bool = False


COMMANDS.update({
    "mcp.external.list": (Empty, McpExternalList),
    "mcp.external.add": (McpExternalAddParams, McpExternalList),
    "mcp.external.remove": (McpExternalRemoveParams, McpExternalList),
    "mcp.external.test": (McpExternalTestParams, McpExternalTestResult),
    "mcp.external.tools": (McpExternalToolsParams, McpExternalToolsResult),
    "arac.list": (Empty, ExternalToolList),
    "arac.fastsh.plan": (FastshPlanParams, FastshPlan),
    "arac.fastsh.apply": (FastshApplyParams, FastshApplyResult),
    "arac.obscura.status": (Empty, ObscuraStatus),
    "arac.obscura.fetch": (ObscuraFetchParams, ObscuraFetchResult),
    "arac.mcp.durum": (Empty, McpDurum),
    "arac.mcp.plan": (McpPlanParams, McpPlan),
    "arac.mcp.apply": (McpApplyParams, McpApplyResult),
    "arac.mcp.remove": (McpRemoveParams, McpApplyResult),
})

# --- 0.5.0: tanılama / gözlemlenebilirlik ---
# Yalnız üst veri: istek gövdesi/argüman, sayfa metni, not/vault içeriği, token/şifre yok. Serbest metin mesajlar
# daemon tarafında sır süzgecinden geçirilir.
DiagLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
DiagSource = Literal["events", "shell"]
DiagReportSource = Literal["ui", "shell"]
DiagDetail = dict[str, str | int | bool | None]


class DiagEvent(M):
    id: Annotated[int, Field(ge=0)]
    ts: Ms
    level: DiagLevel
    category: Annotated[str, Field(max_length=64)]
    name: Annotated[str, Field(max_length=120)]
    duration_ms: Annotated[int, Field(ge=0)] | None = None
    ok: bool = True
    error_class: Annotated[str, Field(max_length=120)] | None = None
    message: str = ""
    detail: DiagDetail = Field(default_factory=dict)


class DiagQueryParams(M):
    source: DiagSource = "events"  # shell: data/logs/shell.log (kabuk günlüğü; satır sayısı sınırlı)
    level: DiagLevel | None = None
    category: Annotated[str, Field(max_length=64)] | None = None
    since: Ms | None = None
    until: Ms | None = None
    query: Annotated[str, Field(max_length=200)] | None = None
    slow_only: bool = False  # eşik üstü (yavaş) komut/işlemler
    errors_only: bool = False  # hata ya da başarısız işlemler
    offset: Annotated[int, Field(ge=0, le=100000)] = 0
    limit: Annotated[int, Field(ge=1, le=200)] = 50


class DiagQueryResult(M):
    source: DiagSource = "events"
    items: list[DiagEvent]
    total: Annotated[int, Field(ge=0)]
    has_more: bool = False


class DiagCommandStat(M):
    name: str
    count: Annotated[int, Field(ge=0)]
    errors: Annotated[int, Field(ge=0)]
    p50_ms: Annotated[float, Field(ge=0)]
    p95_ms: Annotated[float, Field(ge=0)]
    max_ms: Ms


class DiagFileSize(M):
    name: str
    bytes: Annotated[int, Field(ge=0)]


class DiagStats(M):
    total: Annotated[int, Field(ge=0)]
    errors: Annotated[int, Field(ge=0)]
    warnings: Annotated[int, Field(ge=0)]
    failures: Annotated[int, Field(ge=0)] = 0  # ok=false olaylar (beklenen kullanıcı hataları dahil)
    commands: list[DiagCommandStat] = Field(default_factory=list)
    slow: list[DiagEvent] = Field(default_factory=list)  # en yavaş işlemler (üst 10)
    recent_errors: list[DiagEvent] = Field(default_factory=list)
    files: list[DiagFileSize] = Field(default_factory=list)  # data/logs dosya adları + boyutları
    logs_bytes: Annotated[int, Field(ge=0)] = 0
    db_bytes: Annotated[int, Field(ge=0)] = 0
    startup_ms: Ms = 0
    uptime_ms: Ms = 0
    memory_mb: Annotated[float, Field(ge=0)] = 0.0
    cpu_pct: Annotated[float, Field(ge=0)] = 0.0
    ws_clients: Annotated[int, Field(ge=0)] = 0
    retention_days: Annotated[int, Field(ge=1)] = 14
    slow_ms: Annotated[int, Field(ge=1)] = 500
    log_level: DiagLevel = "INFO"
    auth: dict[str, int] = Field(default_factory=dict)  # başarılı/başarısız giriş sayaçları (token yok)


def _utf8_max_bytes(n: int):
    """Pydantic `max_length` karakter sayar; bayt sınırı için UTF-8 bayt denetimi (1000×4B emoji reddedilir)."""
    def check(v: str) -> str:
        if len(v.encode("utf-8")) > n:
            raise ValueError(f"en çok {n} UTF-8 bayt olmalı")
        return v
    return AfterValidator(check)


class DiagReportParams(M):
    source: DiagReportSource = "ui"
    level: Literal["warning", "error"] = "error"
    message: Annotated[str, Field(min_length=1, max_length=1000), _utf8_max_bytes(1000)]
    stack: Annotated[str, Field(max_length=8000), _utf8_max_bytes(8000)] = ""
    component: Annotated[str, Field(max_length=120), _utf8_max_bytes(120)] = ""
    count: Annotated[int, Field(ge=1, le=10000)] = 1


class DiagReportResult(M):
    accepted: bool
    id: Annotated[int, Field(ge=0)] | None = None
    reason: str = ""


class DiagExportParams(M):
    out_dir: Annotated[str, Field(max_length=1024)] | None = None  # yoksa data/raporlar; vault dışı yerel klasör


class DiagExportResult(M):
    path: str
    bytes: Annotated[int, Field(ge=0)]
    generated_at: Ms
    event_count: Annotated[int, Field(ge=0)]


class DiagClearParams(M):
    confirm: bool


class DiagClearResult(M):
    deleted: Annotated[int, Field(ge=0)]


COMMANDS.update({
    "diag.query": (DiagQueryParams, DiagQueryResult),
    "diag.stats": (Empty, DiagStats),
    "diag.report": (DiagReportParams, DiagReportResult),
    "diag.export": (DiagExportParams, DiagExportResult),
    "diag.clear": (DiagClearParams, DiagClearResult),
})


# --- 0.6.0 / #12: zamanlanmış rutinler (otomasyonlar) ---
# Rutinler yerel SQLite'ta tutulur; komut rutinleri kabuk olmadan argv listesiyle, ajan rutinleri ise
# masa.toml profilindeki komutla (istem ortam değişkeniyle) çalışır. Çalışma dizini ozel/.depolar için
# fail-closed doğrulanır; çıktı özeti ve hata metinleri maskelenir.
RoutineSchedule = Literal["interval", "cron", "once"]
RoutineAction = Literal["command", "agent"]
RoutineRunStatus = Literal["running", "ok", "error", "timeout", "cancelled", "overlap"]
RoutineTrigger = Literal["schedule", "manual"]
RoutineArg = Annotated[str, Field(max_length=4000)]


class Routine(M):
    id: Id
    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(max_length=500)] = ""
    schedule: RoutineSchedule
    interval_s: Annotated[int, Field(ge=1, le=31_536_000)] | None = None
    cron: Annotated[str, Field(max_length=128)] | None = None
    run_at: Ms | None = None
    action: RoutineAction = "command"
    command: Annotated[str, Field(max_length=1000)] | None = None
    args: Annotated[list[RoutineArg], Field(max_length=64)] = Field(default_factory=list)
    profile: Annotated[str, Field(max_length=80)] | None = None
    account_id: Id | None = None  # None: varsayılan hesap
    prompt: Annotated[str, Field(max_length=16_000)] | None = None
    cwd: Annotated[str, Field(max_length=1024)] | None = None
    timeout_s: Annotated[int, Field(ge=1, le=86_400)] = 300
    enabled: bool = True
    failure_count: Annotated[int, Field(ge=0)] = 0
    max_failures: Annotated[int, Field(ge=1, le=20)] = 3
    next_run_at: Ms | None = None
    last_run_at: Ms | None = None
    last_status: RoutineRunStatus | None = None
    last_error: str | None = None
    running: bool = False
    created_at: Ms
    updated_at: Ms


class RoutineRun(M):
    id: Id
    routine_id: Id
    trigger: RoutineTrigger
    status: RoutineRunStatus
    started_at: Ms
    finished_at: Ms | None = None
    exit_code: int | None = None
    duration_ms: Ms | None = None
    output_summary: str = ""
    error: str | None = None
    session_id: Id | None = None  # ajan çalışmasının oturumu; `history.continue` ile terminalde sürdürülür


class RoutineFinished(M):
    """Rutin çalışması bitti. Çıktı ve hata metni taşınmaz; ayrıntı `routines.runs` ile okunur."""
    routine_id: Id
    name: str
    action: RoutineAction
    trigger: RoutineTrigger
    status: RoutineRunStatus
    failures: Annotated[int, Field(ge=0)] = 0  # art arda kaçıncı hata
    disabled: bool = False  # hata sayısı dolduğu için rutin kapatıldı


EVENTS["routine.finished"] = RoutineFinished


class RoutineList(M):
    routines: list[Routine]
    kill_switch: bool = False


class RoutineCreateParams(M):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(max_length=500)] = ""
    schedule: RoutineSchedule
    interval_s: Annotated[int, Field(ge=1, le=31_536_000)] | None = None
    cron: Annotated[str, Field(max_length=128)] | None = None
    run_at: Ms | None = None
    action: RoutineAction = "command"
    command: Annotated[str, Field(max_length=1000)] | None = None
    args: Annotated[list[RoutineArg], Field(max_length=64)] = Field(default_factory=list)
    profile: Annotated[str, Field(max_length=80)] | None = None
    account_id: Id | None = None  # None: varsayılan hesap
    prompt: Annotated[str, Field(max_length=16_000)] | None = None
    cwd: Annotated[str, Field(max_length=1024)] | None = None
    timeout_s: Annotated[int, Field(ge=1, le=86_400)] = 300
    enabled: bool = True
    max_failures: Annotated[int, Field(ge=1, le=20)] = 3


class RoutineUpdateParams(M):
    id: Id
    name: Annotated[str, Field(min_length=1, max_length=120)] | None = None
    description: Annotated[str, Field(max_length=500)] | None = None
    schedule: RoutineSchedule | None = None
    interval_s: Annotated[int, Field(ge=1, le=31_536_000)] | None = None
    cron: Annotated[str, Field(max_length=128)] | None = None
    run_at: Ms | None = None
    action: RoutineAction | None = None
    command: Annotated[str, Field(max_length=1000)] | None = None
    args: Annotated[list[RoutineArg], Field(max_length=64)] | None = None
    profile: Annotated[str, Field(max_length=80)] | None = None
    account_id: Id | None = None  # None: varsayılan hesap
    prompt: Annotated[str, Field(max_length=16_000)] | None = None
    cwd: Annotated[str, Field(max_length=1024)] | None = None
    timeout_s: Annotated[int, Field(ge=1, le=86_400)] | None = None
    enabled: bool | None = None
    max_failures: Annotated[int, Field(ge=1, le=20)] | None = None


class RoutineIdParams(M):
    id: Id


class RoutineDeleteResult(M):
    id: Id
    deleted: bool


class RoutineRunsParams(M):
    id: Id
    limit: Annotated[int, Field(ge=1, le=200)] = 50


class RoutineRunsResult(M):
    runs: list[RoutineRun]


COMMANDS.update({
    "routines.list": (Empty, RoutineList),
    "routines.create": (RoutineCreateParams, Routine),
    "routines.update": (RoutineUpdateParams, Routine),
    "routines.delete": (RoutineIdParams, RoutineDeleteResult),
    "routines.run_now": (RoutineIdParams, RoutineRun),
    "routines.stop": (RoutineIdParams, Routine),  # yalnız süren çalışmayı keser; zamanlama sürer
    "routines.runs": (RoutineRunsParams, RoutineRunsResult),
})


# --- Zarflar (§4.4) ---

def _pascal(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in name.replace(".", "_").split("_"))


def _request(cmd: str, params: type[M]) -> type[M]:
    # hello'da v serbest: sürüm uyuşmazlığı bad_request değil version_mismatch dönsün.
    v = (int, ...) if cmd == "hello" else (Literal[1], ...)
    return create_model(
        _pascal(cmd) + "Request", __base__=M,
        v=v, id=(Id, ...), cmd=(Literal[cmd], ...), data=(params, ...),
    )


def _event(name: str, data: type[M]) -> type[M]:
    return create_model(
        _pascal(name) + "Event", __base__=M,
        v=(Literal[1], ...), seq=(Annotated[int, Field(ge=0)], ...),
        event=(Literal[name], ...), data=(data, ...),
    )


REQUESTS = [_request(c, p) for c, (p, _) in COMMANDS.items()]
EVENT_MODELS = [_event(e, d) for e, d in EVENTS.items()]

ControlRequest = Annotated[Union[tuple(REQUESTS)], Field(discriminator="cmd")]  # noqa: UP007
ControlEvent = Annotated[Union[tuple(EVENT_MODELS)], Field(discriminator="event")]  # noqa: UP007


class OkResponse(M):
    v: Literal[1]
    id: Id
    ok: Literal[True]
    data: dict[str, JsonValue]  # boş yanıt: {}


class ErrorResponse(M):
    v: Literal[1]
    id: Id
    ok: Literal[False]
    error: ErrorInfo


ControlResponse = Annotated[Union[OkResponse, ErrorResponse], Field(discriminator="ok")]  # noqa: UP007


# --- Terminal soketi metin çerçeveleri (§4.3, §4.5) ---

class AttachFrame(M):
    type: Literal["attach"]
    token: str
    cols: Annotated[int, Field(ge=1, le=1000)]
    rows: Annotated[int, Field(ge=1, le=1000)]


class ResizeFrame(M):
    type: Literal["resize"]
    cols: Annotated[int, Field(ge=1, le=1000)]
    rows: Annotated[int, Field(ge=1, le=1000)]


class ExitFrame(M):
    type: Literal["exit"]
    exit_code: int | None = None


class ResyncFrame(M):
    type: Literal["resync"]


class ErrorFrame(M):
    type: Literal["error"]
    code: ErrorCode
    message: str


TermClientFrame = Annotated[Union[AttachFrame, ResizeFrame], Field(discriminator="type")]  # noqa: UP007
TermServerFrame = Annotated[
    Union[ExitFrame, ResyncFrame, ErrorFrame], Field(discriminator="type")  # noqa: UP007
]


def parse_result(cmd: str, data: JsonValue) -> M:
    """Yanıt yükünü komutun sonuç modeliyle doğrular."""
    return COMMANDS[cmd][1].model_validate(data)
