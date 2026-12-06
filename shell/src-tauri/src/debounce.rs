//! Tek işçili debounce: art arda gelen olaylar sessizlik süresi dolunca tek bir çağrıya iner.
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::time::Duration;

pub(crate) struct Debouncer {
    tx: Sender<()>,
}

impl Debouncer {
    /// `quiet` süre boyunca yeni `poke` gelmezse `action` bir kez çalışır. İşçi iş parçacığı bir tanedir.
    pub(crate) fn new(quiet: Duration, action: impl Fn() + Send + 'static) -> Self {
        let (tx, rx) = mpsc::channel::<()>();
        std::thread::spawn(move || {
            while rx.recv().is_ok() {
                loop {
                    match rx.recv_timeout(quiet) {
                        Ok(()) => continue, // yeni olay: sessizlik sayacı yeniden başlar
                        Err(RecvTimeoutError::Timeout) => {
                            action();
                            break;
                        }
                        Err(RecvTimeoutError::Disconnected) => {
                            action(); // gönderen kapandı: bekleyen son durum kaybolmasın
                            return;
                        }
                    }
                }
            }
        });
        Self { tx }
    }

    pub(crate) fn poke(&self) {
        let _ = self.tx.send(());
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::Arc;

    #[test]
    fn art_arda_olaylar_tek_cagriya_iner() {
        let hits = Arc::new(AtomicUsize::new(0));
        let h = hits.clone();
        let d = Debouncer::new(Duration::from_millis(80), move || {
            h.fetch_add(1, Ordering::SeqCst);
        });
        for _ in 0..20 {
            d.poke();
            std::thread::sleep(Duration::from_millis(5));
        }
        assert_eq!(hits.load(Ordering::SeqCst), 0, "sessizlik dolmadan çağrı yok");
        std::thread::sleep(Duration::from_millis(400));
        assert_eq!(hits.load(Ordering::SeqCst), 1);
    }

    #[test]
    fn ayri_sessizlik_donemleri_ayri_cagri_uretir() {
        let hits = Arc::new(AtomicUsize::new(0));
        let h = hits.clone();
        let d = Debouncer::new(Duration::from_millis(40), move || {
            h.fetch_add(1, Ordering::SeqCst);
        });
        d.poke();
        std::thread::sleep(Duration::from_millis(250));
        d.poke();
        std::thread::sleep(Duration::from_millis(250));
        assert_eq!(hits.load(Ordering::SeqCst), 2);
    }
}
