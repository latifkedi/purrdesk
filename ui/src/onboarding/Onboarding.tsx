// Madde 12 + 10: ilk açılış animasyonu, ardından (kurulum sihirbazı bittikten sonra) rehber turu. App.tsx tek satırla bağlar.
import { useEffect, useRef, useState } from "react";
import { closeTanisma, openTanisma, setSetting } from "../app/actions";
import { insideTauri } from "../lib/daemon";
import { isStarting, STARTUP_GRACE_MS } from "../lib/startup";
import { useStore } from "../lib/store";
import { useOnboardingRequests } from "./controller";
import { Intro } from "./Intro";
import {
  asTanismaStatus, decideTanismaFlow, INTRO_KEY, LOCAL_INTRO, LOCAL_TANISMA_CANDIDATE, LOCAL_TANISMA_INVITE_SEEN, LOCAL_TANISMA_STATUS,
  LOCAL_TOUR, LOCAL_TOUR_CANDIDATE, TOUR_KEY, introCanRelease, introPlan, readFlag, readLocalTanismaStatus, safeLocal, tourDue,
  tryAcquireTanismaLock, writeFlag,
} from "./logic";
import { TanismaNudge } from "./TanismaNudge";
import { Tour } from "./Tour";
import type { TourEnd } from "./Tour";
import "./onboarding.css";

const prefersReduced = () => {
  try { return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true; } catch { return false; }
};

/** Daemon bayrağı yazımı; başarısızlık yutulur ama `false` döner (çağıran oturum içi bastırmaya karar verir). */
const syncDaemon = (key: string): Promise<boolean> => setSetting(key, true).then(() => true, () => false);

type IntroState = "pending" | "play" | "done";

export function Onboarding() {
  const loaded = useStore((s) => s.loaded);
  const conn = useStore((s) => s.conn);
  const everOnline = useStore((s) => s.everOnline);
  const startFailed = useStore((s) => s.startError !== null);
  const settings = useStore((s) => s.settings);
  const reduceSetting = useStore((s) => s.settings["reduce_motion"] === true || s.reduceMotion);
  const requests = useOnboardingRequests();

  const [introState, setIntroState] = useState<IntroState>(() => (readFlag(safeLocal(), LOCAL_INTRO) ? "done" : "pending"));
  const [replayIntro, setReplayIntro] = useState(false);
  const [tourActive, setTourActive] = useState(false);
  const [tourEnded, setTourEnded] = useState(false); // bu oturumda tur bitti/atlandı: bayrak yazılamasa bile yeniden başlamaz
  const decided = useRef(false);
  const [seenRequests, setSeenRequests] = useState(requests);
  const [graceOver, setGraceOver] = useState(false);
  // v0.4 P5: Kurulum → Tanışma → Tur sırası. `fresh`: bu oturumda sıfır kurulum tanıtımı oynatıldı; `tanismaShown`: otomatik açılış bir kez denendi.
  const [fresh, setFresh] = useState(false);
  const [tanismaShown, setTanismaShown] = useState(false);
  const [nudgeHidden, setNudgeHidden] = useState(false);
  const setupReady = useStore((s) => s.setupReady);
  const setupOpen = useStore((s) => s.setupOpen);
  const tanismaOpen = useStore((s) => s.tanismaOpen);
  const tanismaStatus = useStore((s) => s.tanismaStatus);
  const [ownerId] = useState(() => `w${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`);

  const reduced = reduceSetting || prefersReduced();
  const online = conn === "online" && loaded;
  const starting = isStarting(conn, everOnline, graceOver ? STARTUP_GRACE_MS : 0, insideTauri(), startFailed);

  useEffect(() => {
    const t = setTimeout(() => setGraceOver(true), STARTUP_GRACE_MS);
    return () => clearTimeout(t);
  }, []);

  // Karar: ilk kurulum mu, güncelleme mi? Daemon ayarları (snapshot) gelmeden karar verilmez ve tanıtım BAŞLAMAZ:
  // yavaş açılan daemon'da mevcut kullanıcı tanıtım görmesin. Daemon hiç gelmezse karar ertelenir; bağlanınca (loaded) verilir.
  // Durum güncellemeleri zamanlayıcı geri çağrısında yapılır (efekt gövdesinde eşzamanlı setState yok).
  useEffect(() => {
    if (decided.current) return;
    const plan = introPlan({ loaded, settings, localIntro: readFlag(safeLocal(), LOCAL_INTRO) });
    if (plan === "wait") return;
    const t = setTimeout(() => {
      if (decided.current) return;
      decided.current = true;
      const local = safeLocal();
      if (plan === "intro") {
        writeFlag(local, LOCAL_INTRO, true);
        writeFlag(local, LOCAL_TOUR_CANDIDATE, true);
        writeFlag(local, LOCAL_TANISMA_CANDIDATE, true);
        setFresh(true);
        void syncDaemon(INTRO_KEY);
        setIntroState((s) => (s === "done" ? s : "play"));
        return;
      }
      // Yükseltme ya da başka pencerede görülmüş: sessizce işaretle, hiçbir şey oynatma.
      if (plan === "existing") {
        writeFlag(local, LOCAL_INTRO, true);
        writeFlag(local, LOCAL_TOUR, true);
        void syncDaemon(INTRO_KEY);
        void syncDaemon(TOUR_KEY);
      } else if (settings[INTRO_KEY] === true) {
        writeFlag(local, LOCAL_INTRO, true);
      }
      setIntroState("done");
    }, 0);
    return () => clearTimeout(t);
  }, [loaded, settings]);

  // Ayarlar'dan yeniden oynatma / yeniden başlatma istekleri (bayraklara dokunmaz). Türetilmiş durum: işlenen istek sayısı.
  if (requests.intro !== seenRequests.intro || requests.tour !== seenRequests.tour) {
    setSeenRequests(requests);
    if (requests.intro !== seenRequests.intro) { setReplayIntro(true); setIntroState("play"); }
    if (requests.tour !== seenRequests.tour) setTourActive(true);
  }

  // Tanışma akışı kararı (daemon ayarı > yerel yedek; yükseltmede zorlama yok, bir kez nazik davet).
  const local = safeLocal();
  const flow = decideTanismaFlow({
    loaded, settings, daemonStatus: tanismaStatus, localStatus: readLocalTanismaStatus(local),
    localCandidate: fresh || readFlag(local, LOCAL_TANISMA_CANDIDATE), localInviteSeen: readFlag(local, LOCAL_TANISMA_INVITE_SEEN),
    localIntro: readFlag(local, LOCAL_INTRO), endedThisSession: tanismaShown,
  });
  const autoDue = flow === "auto_open" && introState === "done" && setupReady && !tourActive;
  useEffect(() => {
    if (!autoDue) return;
    let calm = 0;
    const t = setInterval(() => {
      const st = useStore.getState();
      const busy = st.setupOpen || st.tanismaOpen || document.querySelector('[aria-modal="true"]') !== null;
      calm = busy ? 0 : calm + 1;
      if (calm < 2) return;
      clearInterval(t);
      setTanismaShown(true); // lider kilidi alınamasa da (başka pencere açtı) bu pencere tekrar denemez
      if (tryAcquireTanismaLock(safeLocal(), ownerId)) openTanisma({ intent: "resume", auto: true });
    }, 500);
    return () => clearInterval(t);
  }, [autoDue, ownerId]);

  // Başka pencere Tanışma'yı bitirdi/reddetti: durum eşitlenir, bu pencerede kendiliğinden açılmış olan pencere kapanır.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key !== LOCAL_TANISMA_STATUS) return;
      const next = asTanismaStatus(e.newValue);
      if (!next) return;
      useStore.setState({ tanismaStatus: next });
      if ((next === "tamamlandi" || next === "reddedildi") && useStore.getState().tanismaAutoOpened) closeTanisma();
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Tur: tanıtım bitince, kurulum sihirbazı/başka pencere açık değilken, iki ardışık yoklamada sakinse başlar.
  const due = loaded && introState === "done" && !tourActive && flow !== "auto_open" && tourDue(settings, {
    tour: readFlag(safeLocal(), LOCAL_TOUR), candidate: readFlag(safeLocal(), LOCAL_TOUR_CANDIDATE), endedThisSession: tourEnded,
  });
  useEffect(() => {
    if (!due) return;
    let calm = 0;
    const t = setInterval(() => {
      const busy = useStore.getState().setupOpen || useStore.getState().tanismaOpen || document.querySelector('[aria-modal="true"]') !== null;
      calm = busy ? 0 : calm + 1;
      if (calm >= 2) { clearInterval(t); setTourActive(true); }
    }, 500);
    return () => clearInterval(t);
  }, [due]);

  const endTour = (why: TourEnd) => {
    setTourActive(false);
    if (why === "external") return;
    setTourEnded(true);
    if (why === "unavailable") return; // hiçbir adımın hedefi bulunamadı: görüldü sayılmaz, bir sonraki açılışta yeniden denenir
    const local = safeLocal();
    writeFlag(local, LOCAL_TOUR, true);
    writeFlag(local, LOCAL_TOUR_CANDIDATE, false);
    void syncDaemon(TOUR_KEY);
  };

  const endIntro = () => {
    if (!replayIntro) writeFlag(safeLocal(), LOCAL_INTRO, true);
    setReplayIntro(false);
    setIntroState("done");
  };

  return (
    <>
      {introState === "play" && (
        <Intro reduced={reduced} ready={replayIntro || introCanRelease({ loaded, conn, starting })} onDone={endIntro} />
      )}
      {/* Daemon kopunca tur durur (arayüz altında kalır); bağlanınca kaldığı adımdan sürer. */}
      {tourActive && introState !== "play" && online && <Tour reduced={reduced} onEnd={endTour} />}
      {(flow === "gentle_invite" || flow === "resume_banner") && introState === "done" && !tourActive && !due && !setupOpen && !tanismaOpen && !nudgeHidden && (
        <TanismaNudge kind={flow} onHide={() => setNudgeHidden(true)} />
      )}
    </>
  );
}
