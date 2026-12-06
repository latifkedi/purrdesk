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
Provider = Literal["claude", "antigravity", "codex"]
# P33: kota değerinin kesinliği. official = sağlayıcının kendi alanı; measured = Masa'nın okuduğu önbellek/dosya;
# estimated = varsayım (ör. sıfırlanma geçti → 0). Kaynak yoksa değer null (bilinmiyor), asla 0 uydurulmaz.
QuotaCertainty = Literal["official", "measured", "estimated"]
EventSource = Literal["hook", "process", "session_file"]
Confidence = Literal["certain", "external"]
AttentionState = Literal["permission", "your_turn", "error"]
NoteStatus = Literal["acik", "isleniyor", "bitti", "arsiv"]
NoteKind = Literal["link", "metin"]  # metinde http(s) adresi varsa link (otomatik)
NoteSource = Literal["masa", "cli", "telegram"]
NoteMediaKind = Literal["image", "video"]
# Yalnız üst veri (araç adı, olay türü); prompt ve terminal içeriği girmez (§4.8).
Detail = dict[str, str | int | bool | None]


class M(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Empty(M):
    pass


class ErrorInfo(M):
    code: ErrorCode
    message: str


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
    # v0.3: tam temiz oturum başlığı (tooltip için; gizli/E4 oturumlarda None)
    title_full: str | None = None
    # v0.3: kabuk/terminal içinde çalışan canlı alt süreç var mı (boş kabuğu kapatma onayından ayırt etmek için)
    has_active_process: bool = False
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


class BriefNewsItem(M):
    title: Annotated[str, Field(min_length=1)]
    source: Annotated[str, Field(min_length=1)]
    url: Annotated[str, Field(min_length=1)]
    published_at: str


class BriefMarketItem(M):
    key: Annotated[str, Field(min_length=1)]
    label: Annotated[str, Field(min_length=1)]
    value: float
    change_pct: float
    as_of: Annotated[str, Field(min_length=1)]
    stale: bool


class DailyBrief(M):
    generated_at: Annotated[str, Field(min_length=1)]
    expires_at: Annotated[str, Field(min_length=1)]
    stale: bool = False
    news: Annotated[list[BriefNewsItem], Field(max_length=3)]
    markets: Annotated[list[BriefMarketItem], Field(min_length=4, max_length=4)]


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


class QuotaState(M):
    """P33: Claude hesap kullanımı AccountUsage'da; burada yalnız Antigravity son kota hatası ve havuz göstergesi."""
    antigravity_last_error_at: Ms | None = None
    pool: QuotaPool | None = None
    # 24.11 paket D: `[quota] pool_file` tanımlı mı (pool null iken "kaynak yok" ile "dosya okunamadı"yı ayırır)
    pool_configured: bool = False
    antigravity: AgyQuota | None = None  # W1-D
    pool_status: PoolStatus | None = None  # W1-D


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
    tool: Literal["claude", "agy", "codex", "api"]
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


class NoteMedia(M):
    """Paket C: nota bağlı içerik-adresli resim/video üst verisi ve kısa ömürlü imzalı URL."""
    id: Annotated[int, Field(ge=1)]
    sha256: Sha256
    mime: str
    kind: NoteMediaKind
    size_bytes: Annotated[int, Field(ge=1)]
    original_name: str
    created_at: Ms
    position: Annotated[int, Field(ge=0)] = 0
    url: str | None = None
    url_expires_at: Ms | None = None


class Note(M):
    id: Annotated[int, Field(ge=1)]
    text: str
    kind: NoteKind
    status: NoteStatus
    source: NoteSource
    project: str | None = None
    agent_note: str | None = None  # işleyen ajanın kısa sonucu
    created_at: Ms
    updated_at: Ms
    media: list[NoteMedia] = Field(default_factory=list)


class RestoreItem(M):
    """P27: son düzendeki bir terminal. `key` eski terminal kimliğidir (düzen eşlemesi için)."""
    key: Id
    profile: str
    project_id: Id | None = None
    worktree_id: Id | None = None
    account_id: Id | None = None
    account_label: str | None = None
    title: str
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
    daily_brief: DailyBrief | None = None
    vault_root: str = ""
    code_root: str = ""
    profiles: list[ProfileSummary] = Field(default_factory=list)
    accounts: list[AccountSummary] = Field(default_factory=list)
    account_switch: AccountSwitch | None = None
    safe_mode: bool = False
    notes: list[Note] = Field(default_factory=list)
    restore: RestoreOffer | None = None
    panels: list[DataPanel] = Field(default_factory=list)  # F3-1
    quota: QuotaState | None = None
    components: list[ComponentInfo] = Field(default_factory=list)  # U7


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
    tool: Literal["claude", "agy", "codex"]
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


class NoteMediaRef(M):
    sha256: Sha256
    original_name: Annotated[str, Field(min_length=1, max_length=255)]


# Not metni sınırı (16 KiB, medya yoksa boş değil) daemon'da denetlenir: şema hatası istek kimliğini kaybettirmesin.
class NoteAddParams(M):
    text: str = ""
    project: str | None = None
    source: NoteSource = "masa"
    media: list[NoteMediaRef] = Field(default_factory=list)


class NoteMediaAttachParams(M):
    note_id: Annotated[int, Field(ge=1)]
    sha256: Sha256
    original_name: Annotated[str, Field(min_length=1, max_length=255)]


class NoteMediaDetachParams(M):
    note_id: Annotated[int, Field(ge=1)]
    sha256: Sha256


class NoteMediaSignParams(M):
    sha256: Sha256


class NoteMediaSigned(M):
    sha256: Sha256
    url: str
    expires_at: Ms


class NoteUpdateParams(M):
    id: Annotated[int, Field(ge=1)]
    status: NoteStatus | None = None
    agent_note: str | None = None  # "" temizler
    project: str | None = None  # "" temizler


class NoteDeleteParams(M):
    id: Annotated[int, Field(ge=1)]


class NoteListParams(M):
    status: NoteStatus | None = None


class NoteList(M):
    notes: list[Note]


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


class HistorySessionsParams(M):
    project: str | None = None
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
    removed: bool
    branch_deleted: bool
    message: str


# --- W2-W: worktree dal görünümü (salt okunur: ahead/behind, değişen dosyalar, diff) ---

WorktreeScope = Literal["work", "branch"]  # work: çalışma klasörü (HEAD'e göre); branch: tabandan bu yana commit'ler


class WorktreeViewItem(M):
    info: WorktreeInfo
    ahead: int | None = None  # tabana göre önde commit; None = hesaplanamadı (taban yok / zaman aşımı / klasör yok)
    behind: int | None = None
    fork_ts: Ms | None = None  # tabandan ayrıldığı noktanın commit zamanı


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


class LaunchTemplate(M):
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    label: Annotated[str, Field(min_length=1, max_length=60)]
    profile: Id
    where: TemplateWhere  # project: seçili projenin klasöründe; chief: şef klasöründe
    prompt: Annotated[str, Field(max_length=1500)] = ""  # ilk mesaj; {proje} {klasor} {yonetim} yer tutucuları
    builtin: bool = False  # masa.toml'dan gelir; silinemez


class TemplateList(M):
    items: list[LaunchTemplate]


class TemplateSaveParams(M):
    id: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")] | None = None  # None = yeni
    label: Annotated[str, Field(min_length=1, max_length=60)]
    profile: Id
    where: TemplateWhere
    prompt: Annotated[str, Field(max_length=1500)] = ""


class TemplateDeleteParams(M):
    id: Id


class TemplateLaunchParams(M):
    template_id: Id
    project_id: Id | None = None  # where=project için zorunlu, chief için verilmez
    account_id: Id | None = None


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
    "terminal.continue": (TerminalContinueParams, Terminal),
    "terminal.seal": (TerminalSealParams, Terminal),
    "terminal.seal_cancel": (TerminalSealParams, Terminal),
    "terminal.set_hidden": (TerminalHiddenParams, Terminal),
    "restore.run": (Empty, RestoreResult),
    "restore.dismiss": (Empty, Empty),
    "note.list": (NoteListParams, NoteList),
    "note.add": (NoteAddParams, Note),
    "note.update": (NoteUpdateParams, Note),
    "note.delete": (NoteDeleteParams, Empty),
    "note.media_attach": (NoteMediaAttachParams, Note),
    "note.media_detach": (NoteMediaDetachParams, Note),
    "note.media_sign": (NoteMediaSignParams, NoteMediaSigned),
    "history.search": (HistorySearchParams, HistorySearchResult),
    "history.sessions": (HistorySessionsParams, HistorySessionList),
    "history.session": (HistorySessionParams, HistorySessionDetail),
    "history.continue": (HistoryContinueParams, Terminal),
    "worktree.list": (WorktreeListParams, WorktreeList),
    "worktree.remove": (WorktreeRemoveParams, WorktreeRemoveResult),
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


class TerminalExited(M):
    id: Id
    exit_code: int | None = None


class AttentionChanged(M):
    items: list[AttentionItem]


class TasksChanged(M):
    tasks: list[Task]


class NoteDeleted(M):
    id: Annotated[int, Field(ge=1)]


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
    "note.changed": Note,
    "note.deleted": NoteDeleted,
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


# 24.11 paket D: hava paneli konum seçimi (yerel Türkiye il listesi + Open-Meteo geocoding; seçim masa.local.toml'a)
class WeatherPlace(M):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    admin1: Annotated[str, Field(max_length=60)] | None = None  # il / eyalet
    country: Annotated[str, Field(max_length=60)] | None = None
    country_code: Annotated[str, Field(max_length=2)] | None = None
    latitude: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]
    longitude: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]


class WeatherSearchParams(M):
    query: Annotated[str, Field(max_length=80)]


class WeatherSearchResult(M):
    places: list[WeatherPlace]
    online: bool  # çevrim içi arama yapıldı; false: ağ yok ya da sorgu kısa (yalnız yerel il listesi)
    note: str | None = None


COMMANDS.update({
    "weather.search": (WeatherSearchParams, WeatherSearchResult),
    "weather.set": (WeatherPlace, WeatherPlace),
})


# W1-C + v0.3: Fikirler paneli (yerel SQLite + canlı salt-okunur vault fikirleri tek listede)
IdeaStatus = Literal["demleniyor", "plana_alindi", "birakildi"]
IdeaSource = Literal["masa", "ajan", "ice_aktarim", "vault_inbox", "vault_not"]


class Idea(M):
    id: Annotated[int, Field(ge=0)]  # >=1 yerel SQLite kaydı; 0 salt-okunur vault fikri
    key: Annotated[str, Field(max_length=120)] = ""
    title: Annotated[str, Field(min_length=1, max_length=120)]
    note: Annotated[str, Field(max_length=2000)]
    status: IdeaStatus
    source: IdeaSource
    file: Annotated[str, Field(max_length=160)] = ""
    category: Annotated[str, Field(max_length=160)] = ""
    readonly: bool = False
    sources: list[IdeaSource] = Field(default_factory=list)
    created_at: Ms
    updated_at: Ms


class IdeaList(M):
    ideas: list[Idea]


class IdeaListParams(M):
    status: IdeaStatus | None = None
    source: IdeaSource | None = None
    query: Annotated[str, Field(max_length=120)] | None = None


class IdeaAddParams(M):
    title: str
    note: str = ""
    status: IdeaStatus = "demleniyor"


class IdeaUpdateParams(M):
    id: Annotated[int, Field(ge=1)]
    title: str | None = None
    note: str | None = None
    status: IdeaStatus | None = None


class IdeaDeleteParams(M):
    id: Annotated[int, Field(ge=1)]


class IdeaCandidate(M):
    origin: Annotated[str, Field(min_length=1, max_length=80)]
    title: Annotated[str, Field(max_length=120)]
    note: Annotated[str, Field(max_length=400)]
    file: Annotated[str, Field(max_length=160)]  # kaynak: "inbox.md" ya da "02-notlar/<not>.md"
    category: Annotated[str, Field(max_length=160)] = ""


class IdeaCandidateList(M):
    candidates: list[IdeaCandidate]


class IdeaImportItem(M):
    origin: Annotated[str, Field(min_length=1, max_length=80)]
    title: str
    note: str = ""


class IdeaImportParams(M):
    items: Annotated[list[IdeaImportItem], Field(min_length=1, max_length=50)]


COMMANDS.update({
    "idea.list": (IdeaListParams, IdeaList),
    "idea.add": (IdeaAddParams, Idea),
    "idea.update": (IdeaUpdateParams, Idea),
    "idea.delete": (IdeaDeleteParams, Empty),
    "idea.candidates": (Empty, IdeaCandidateList),
    "idea.import": (IdeaImportParams, IdeaList),
})
EVENTS["ideas.changed"] = IdeaList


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
WizardToolTarget = Literal["claude", "agy", "codex", "gemini", "obsidian"]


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
    note: str | None = None  # ör. Git for Windows uyarısı, "claude update" önerisi
    manual_url: str


class SetupProgress(M):
    target: SetupTarget
    phase: SetupPhase
    message: str | None = None  # kısa Türkçe ileti (komut çıktısı değil)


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
    "tabs", "navigate", "snapshot", "click", "type", "scroll", "wait", "screenshot",
]
BrowserAgentRef = Annotated[str, Field(pattern=r"^e[1-9][0-9]{0,3}$")]


class BrowserAgentExecParams(M):
    action: BrowserAgentAction
    page_id: BrowserPageId | None = None
    url: BrowserOptUrl = ""
    new_tab: bool = False
    ref: BrowserAgentRef | None = None
    text: Annotated[str, Field(max_length=2000)] = ""
    delta_y: Annotated[int, Field(ge=-10000, le=10000)] = 0
    wait_ms: Annotated[int, Field(ge=50, le=10000)] = 500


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


class BrowserAgentReplyParams(M):
    request_id: Id
    ok: bool
    page_id: str | None = None
    url: str = ""
    title: str = ""
    snapshot: Annotated[str, Field(max_length=20000)] = ""
    image_b64: Annotated[str, Field(max_length=3_000_000)] = ""
    message: Annotated[str, Field(max_length=400)] = ""


class BrowserAgentStopParams(M):
    reason: Annotated[str, Field(max_length=200)] = "kullanıcı durdurdu (Esc)"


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
