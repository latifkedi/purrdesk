// Notlar kuyruğu (P21) ve hava/veri panelleri (Paket D) eylemleri.
import { client } from "../connection";
import { upsertNote } from "../../lib/notes";
import type { Note, NoteMediaRef, NoteMediaSigned, NoteStatus, WeatherPlace, WeatherSearchResult } from "../../lib/protocol.gen";
import type { ControlError } from "../../lib/socket";
import { useStore } from "../../lib/store";

/** Notlar (P21 + Paket C): ekleme yolu daemon'da tek (`note.add`); sonuç depoya hemen işlenir, olay gelince tekrar zararsız. */
export async function addNote(text: string, media: NoteMediaRef[] = []): Promise<Note> {
  const params = media.length > 0 ? { text, source: "masa" as const, media } : { text, source: "masa" as const };
  const note = await client.request("note.add", params);
  // P25 §4: yeni not listenin başına kayarak gelir (liste geçişi; desteklenmezse doğrudan)
  useStore.setState((s) => ({ notes: upsertNote(s.notes, note) }));
  return note;
}

export async function attachNoteMedia(noteId: number, sha256: string, originalName: string): Promise<Note> {
  const note = await client.request("note.media_attach", { note_id: noteId, sha256, original_name: originalName });
  useStore.setState((s) => ({ notes: upsertNote(s.notes, note) }));
  return note;
}

export async function detachNoteMedia(noteId: number, sha256: string): Promise<Note> {
  const note = await client.request("note.media_detach", { note_id: noteId, sha256 });
  useStore.setState((s) => ({ notes: upsertNote(s.notes, note) }));
  return note;
}

export async function signNoteMedia(sha256: string): Promise<NoteMediaSigned> {
  return client.request("note.media_sign", { sha256 });
}

export async function setNoteStatus(id: number, status: NoteStatus): Promise<void> {
  const note = await client.request("note.update", { id, status });
  useStore.setState((s) => ({ notes: upsertNote(s.notes, note) }));
}

/** Not zaten silinmişse (not_found) yerelden de kaldırılır; başka hata üst katmana gider. */
export async function deleteNote(id: number): Promise<void> {
  try {
    await client.request("note.delete", { id });
  } catch (e) {
    if ((e as ControlError).code !== "not_found") throw e;
  }
  useStore.setState((s) => ({ notes: s.notes.filter((n) => n.id !== id) }));
}

/** Paket D: hava konumu arama. Ağ yoksa daemon yerel il listesini ve bir not döner; bağlantı yoksa hata iletisi. */
export async function searchWeatherPlaces(query: string): Promise<WeatherSearchResult | string> {
  try {
    return await client.request("weather.search", { query: query.slice(0, 80) });
  } catch (e) {
    return (e as Error).message || "Arama yapılamadı";
  }
}

/** Seçilen şehri kalıcı kaydettirir (masa.local.toml [panels.hava]); başarıda null, hatada ileti. */
export async function setWeatherPlace(place: WeatherPlace): Promise<string | null> {
  try {
    const saved = await client.request("weather.set", place);
    const hava = useStore.getState().panels.find((p) => p.name === "hava");
    useStore.getState().set({
      weatherPending: saved.name,
      weatherPendingAt: Date.now(),
      weatherBaseline: {
        targetCity: saved.name,
        lastError: hava?.last_error ?? null,
        lastErrorAt: hava?.last_error_at ?? null,
        generatedAt: hava?.generated_at ?? null,
      },
    });
    return null;
  } catch (e) {
    return (e as Error).message || "Şehir kaydedilemedi";
  }
}
