"""P34: başlatma şablonları (profil + yer + ilk mesaj). Hazır olanlar masa.toml `[[templates]]`'ten, kullanıcınınkiler
`settings.launch_templates`'ten gelir. Çalıştırma yolu `terminals.open`'dır: proje klasörü, profil ve hesap oradaki
denetimlerden geçer; şablon yanlış klasörde açamaz (istemci yol vermez, yalnız proje kimliği)."""

import logging
import re
import secrets
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import protocol as p
from .terminal.profiles import plan_mode
from .ws_control import ControlError

LOG = logging.getLogger("masa.templates")
SETTING_KEY = "launch_templates"
MAX_USER = 20
# 0.5.0: plan/incele rolleri yalnız plan modundaki profille (claude --permission-mode plan / agy --mode plan) kaydedilir/açılır.
_PLAN_ROLES = frozenset({"plan", "incele"})
# İlk mesaj MASA_FIRST_PROMPT ile kabuğa ortam değişkeni olarak geçer. `.cmd`/cmd.exe shim'i (BatBadBut) kullanan
# profillerde tırnak, %, &, |, <, >, backtick ve $( reddedilir. `.exe`/`.ps1` çözen güvenli profillerde (opencode,
# claude*, agy*) pwsh 7 bu karakterleri tek argüman taşır; PowerShell 5.1 geri dönüşünde gömülü `"` bayrağa
# dönüşebildiği için çift tırnak tüm MASA_FIRST_PROMPT profillerinde reddedilir.
_TEHLIKELI_PROMPT = re.compile(r'["%&|<>`]|\$\(')
_PROMPT_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
_PROMPT_TOKEN = re.compile(r"[^\s;|&(){},]+")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f  ‪-‮⁦-⁩]")  # NUL, kontrol, bidi


def clean_text(text: str) -> str:
    """Tek satır: satır sonu/sekme boşluk olur, kalan kontrol ve yön karakterleri atılır."""
    return _CTRL.sub("", re.sub(r"[\r\n\t]+", " ", text)).strip()


def supports_prompt(spec: Any) -> bool:
    args = spec.get("args") if isinstance(spec, dict) else None
    return isinstance(args, list) and any("MASA_FIRST_PROMPT" in str(a) for a in args)


def parse_builtin(raw: Any) -> list[p.LaunchTemplate]:
    """masa.toml kayıtları; bozuk olan atlanır (daemon açılışı bozulmaz)."""
    out: list[p.LaunchTemplate] = []
    for rec in raw or ():
        try:
            label_en = rec.get("label_en")
            prompt_en = rec.get("prompt_en")
            out.append(p.LaunchTemplate(
                id=str(rec.get("id", "")), label=clean_text(str(rec.get("label", ""))),
                label_en=clean_text(str(label_en)) or None if label_en is not None else None,
                profile=str(rec.get("profile", "")), where=rec.get("where", "project"),
                prompt=clean_text(str(rec.get("prompt", ""))),
                prompt_en=clean_text(str(prompt_en)) or None if prompt_en is not None else None,
                role=rec.get("role"), builtin=True))
        except ValidationError:
            LOG.warning("masa.toml şablonu geçersiz, atlandı")
    seen: set[str] = set()
    return [t for t in out if not (t.id in seen or seen.add(t.id))]


def _cmd_call(text: Any) -> bool:
    """Metinde gerçek bir cmd/cmd.exe çağrısı ya da .cmd/.bat komutu/argümanı var mı (tırnaklı mesaj gövdesi hariç)."""
    clean = _PROMPT_QUOTED.sub(" ", str(text))
    for token in _PROMPT_TOKEN.findall(clean):
        name = Path(token.strip("\"'")).name.lower()
        if name in ("cmd", "cmd.exe") or name.endswith((".cmd", ".bat")):
            return True
    return False


def _prompt_mode(profile: str, spec: Any) -> str | None:
    """İlk mesaj denetim kipi: `cmd` = cmd/cmd.exe ya da .cmd/.bat shim'i (tam tehlikeli küme); `quote` =
    güvenli OpenCode yolu (pwsh 7/5.1; yalnız çift tırnak); None = diğer profiller (mevcut davranış korunur)."""
    if isinstance(spec, dict):
        if _cmd_call(spec.get("command", "")):
            return "cmd"
        args = spec.get("args")
        if isinstance(args, list):
            for arg in args:
                if _cmd_call(arg):
                    return "cmd"
    if str(profile).lower().startswith("opencode") or supports_prompt(spec):
        return "quote"
    return None


def _check_prompt_safe(prompt: str, profile: str, spec: Any) -> None:
    """İlk mesajda kabuk enjeksiyonu/kaçışına yol açabilecek karakterler reddedilir (içerik loglanmaz)."""
    if not prompt:
        return
    mode = _prompt_mode(profile, spec)
    if mode == "cmd" and _TEHLIKELI_PROMPT.search(prompt):
        raise ControlError("bad_request", "ilk mesaj güvenli olmayan karakter içeriyor (\" % & | < > ` $( )")
    if mode == "quote" and '"' in prompt:
        raise ControlError("bad_request", "ilk mesaj çift tırnak içeremiyor")


class TemplateService:
    def __init__(self, cfg: Any, db: Any, terminals: Any, roots: Any) -> None:
        self.cfg, self.db, self.terminals, self.roots = cfg, db, terminals, roots
        self.builtin = parse_builtin(getattr(cfg, "templates", ()))

    def user_items(self) -> list[p.LaunchTemplate]:
        out: list[p.LaunchTemplate] = []
        raw = self.db.settings().get(SETTING_KEY)
        for rec in raw if isinstance(raw, list) else ():
            try:
                out.append(p.LaunchTemplate.model_validate({**rec, "builtin": False}))
            except (ValidationError, TypeError, AttributeError):
                LOG.warning("kayıtlı şablon geçersiz, atlandı")
        taken = {t.id for t in self.builtin}
        return [t for t in out if not (t.id in taken or taken.add(t.id))]

    def items(self) -> list[p.LaunchTemplate]:
        return [*self.builtin, *self.user_items()]

    def _persist(self, users: list[p.LaunchTemplate]) -> None:
        self.db.set_setting(SETTING_KEY, [t.model_dump(exclude={"builtin"}) for t in users])

    def _check_role(self, role: str | None, profile: str, spec: Any) -> None:
        """plan/incele rolü plan modundaki profille eşleşmeli; değilse tam yetkili profille kaydedilip açılamaz."""
        if role in _PLAN_ROLES and not plan_mode(spec):
            raise ControlError("bad_request", "plan/incele rolü plan modundaki bir profil gerektirir")

    def _validate(self, label: str, profile: str, prompt: str, role: str | None = None) -> tuple[str, str]:
        label, prompt = clean_text(label), clean_text(prompt)
        if not label:
            raise ControlError("bad_request", "şablon adı boş")
        spec = self.cfg.profiles.get(profile)
        if spec is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        self._check_role(role, profile, spec)
        if prompt and not supports_prompt(spec):
            raise ControlError("bad_request", "bu profil ilk mesajı desteklemiyor")
        if prompt.startswith("-"):  # `claude $env:MASA_FIRST_PROMPT`: tireyle başlayan değer bayrak sayılır
            raise ControlError("bad_request", "ilk mesaj '-' ile başlayamaz")
        _check_prompt_safe(prompt, profile, spec)
        return label, prompt

    async def list(self, _: p.Empty) -> p.TemplateList:
        return p.TemplateList(items=self.items())

    async def save(self, params: p.TemplateSaveParams) -> p.TemplateList:
        label, prompt = self._validate(params.label, params.profile, params.prompt, params.role)
        users = self.user_items()
        if params.id is None:
            if len(users) >= MAX_USER:
                raise ControlError("limit_reached", f"en çok {MAX_USER} kendi şablonun olabilir")
            tid = f"u-{secrets.token_hex(4)}"
            users.append(p.LaunchTemplate(id=tid, label=label, profile=params.profile, where=params.where, prompt=prompt,
                                          role=params.role))
        else:
            if any(t.id == params.id for t in self.builtin):
                raise ControlError("bad_request", "hazır şablon değiştirilemez")
            i = next((k for k, t in enumerate(users) if t.id == params.id), None)
            if i is None:
                raise ControlError("not_found", "şablon yok")
            users[i] = p.LaunchTemplate(id=params.id, label=label, profile=params.profile, where=params.where, prompt=prompt,
                                        role=params.role)
        self._persist(users)
        return p.TemplateList(items=self.items())

    async def delete(self, params: p.TemplateDeleteParams) -> p.TemplateList:
        if any(t.id == params.id for t in self.builtin):
            raise ControlError("bad_request", "hazır şablon silinemez")
        users = self.user_items()
        rest = [t for t in users if t.id != params.id]
        if len(rest) == len(users):
            raise ControlError("not_found", "şablon yok")
        self._persist(rest)
        return p.TemplateList(items=self.items())

    def render(self, tpl: p.LaunchTemplate, root: Path | None, lang: str = "tr", folder: Path | None = None) -> str:
        vals = {"{proje}": root.name if root else "", "{klasor}": str(folder or root or ""),
                "{yonetim}": str(self.cfg.chef_cwd)}
        text = tpl.prompt_en if lang == "en" and tpl.prompt_en else tpl.prompt
        for k, v in vals.items():
            text = text.replace(k, clean_text(v))
        return clean_text(text)

    async def launch(self, params: p.TemplateLaunchParams) -> p.Terminal:
        tpl = next((t for t in self.items() if t.id == params.template_id), None)
        if tpl is None:
            raise ControlError("not_found", "şablon yok")
        root: Path | None = None
        if tpl.where == "project":
            if params.project_id is None:
                raise ControlError("bad_request", "bu şablon bir proje ister")
            root = self.roots().get(params.project_id)
            if root is None:
                raise ControlError("not_found", "proje yok")
        elif params.project_id is not None:
            raise ControlError("bad_request", "bu şablon projeyle açılmaz (şef klasörü)")
        elif params.worktree_id is not None:
            raise ControlError("bad_request", "bu şablon projeyle açılmaz (şef klasörü)")
        spec = self.cfg.profiles.get(tpl.profile)
        if spec is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        self._check_role(tpl.role, tpl.profile, spec)
        folder = await self.terminals._cwd(params.project_id, params.worktree_id) if params.worktree_id else None
        prompt = self.render(tpl, Path(root) if root else None, params.lang, folder)
        if prompt and not supports_prompt(spec):
            raise ControlError("bad_request", "bu profil ilk mesajı desteklemiyor")
        if prompt.startswith("-"):  # yer tutucu (ör. '-x' adlı proje klasörü) sonrası da bayrak olamaz
            raise ControlError("bad_request", "ilk mesaj '-' ile başlayamaz")
        _check_prompt_safe(prompt, tpl.profile, spec)
        open_params = p.TerminalOpenParams(project_id=params.project_id, profile=tpl.profile, account_id=params.account_id,
                                           worktree_id=params.worktree_id, hidden=params.hidden)
        # klasör, hesap, terminal sınırı ve gizlilik denetimleri terminals.open'dadır
        return await self.terminals.open(open_params, extra_env={"MASA_FIRST_PROMPT": prompt} if prompt else None)


def setup_templates(app: Any) -> TemplateService:
    st = app.state
    svc = TemplateService(st.config, st.db, st.terminals, st.vault.folders)
    st.templates = svc
    st.hub.register("template.list", svc.list)
    st.hub.register("template.save", svc.save)
    st.hub.register("template.delete", svc.delete)
    st.hub.register("template.launch", svc.launch)
    return svc
