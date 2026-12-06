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
from .ws_control import ControlError

LOG = logging.getLogger("masa.templates")
SETTING_KEY = "launch_templates"
MAX_USER = 20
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
            out.append(p.LaunchTemplate(
                id=str(rec.get("id", "")), label=clean_text(str(rec.get("label", ""))),
                profile=str(rec.get("profile", "")), where=rec.get("where", "project"),
                prompt=clean_text(str(rec.get("prompt", ""))), builtin=True))
        except ValidationError:
            LOG.warning("masa.toml şablonu geçersiz, atlandı")
    seen: set[str] = set()
    return [t for t in out if not (t.id in seen or seen.add(t.id))]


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

    def _validate(self, label: str, profile: str, prompt: str) -> tuple[str, str]:
        label, prompt = clean_text(label), clean_text(prompt)
        if not label:
            raise ControlError("bad_request", "şablon adı boş")
        spec = self.cfg.profiles.get(profile)
        if spec is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        if prompt and not supports_prompt(spec):
            raise ControlError("bad_request", "bu profil ilk mesajı desteklemiyor")
        if prompt.startswith("-"):  # `claude $env:MASA_FIRST_PROMPT`: tireyle başlayan değer bayrak sayılır
            raise ControlError("bad_request", "ilk mesaj '-' ile başlayamaz")
        return label, prompt

    async def list(self, _: p.Empty) -> p.TemplateList:
        return p.TemplateList(items=self.items())

    async def save(self, params: p.TemplateSaveParams) -> p.TemplateList:
        label, prompt = self._validate(params.label, params.profile, params.prompt)
        users = self.user_items()
        if params.id is None:
            if len(users) >= MAX_USER:
                raise ControlError("limit_reached", f"en çok {MAX_USER} kendi şablonun olabilir")
            tid = f"u-{secrets.token_hex(4)}"
            users.append(p.LaunchTemplate(id=tid, label=label, profile=params.profile, where=params.where, prompt=prompt))
        else:
            if any(t.id == params.id for t in self.builtin):
                raise ControlError("bad_request", "hazır şablon değiştirilemez")
            i = next((k for k, t in enumerate(users) if t.id == params.id), None)
            if i is None:
                raise ControlError("not_found", "şablon yok")
            users[i] = p.LaunchTemplate(id=params.id, label=label, profile=params.profile, where=params.where, prompt=prompt)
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

    def render(self, tpl: p.LaunchTemplate, root: Path | None) -> str:
        vals = {"{proje}": root.name if root else "", "{klasor}": str(root) if root else "",
                "{yonetim}": str(self.cfg.chef_cwd)}
        text = tpl.prompt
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
        spec = self.cfg.profiles.get(tpl.profile)
        if spec is None:
            raise ControlError("forbidden_profile", "profil izinli değil")
        prompt = self.render(tpl, Path(root) if root else None)
        if prompt and not supports_prompt(spec):
            raise ControlError("bad_request", "bu profil ilk mesajı desteklemiyor")
        if prompt.startswith("-"):  # yer tutucu (ör. '-x' adlı proje klasörü) sonrası da bayrak olamaz
            raise ControlError("bad_request", "ilk mesaj '-' ile başlayamaz")
        open_params = p.TerminalOpenParams(project_id=params.project_id, profile=tpl.profile, account_id=params.account_id)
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
