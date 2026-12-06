// P32: terminal kaydı görüntüleyici sarmalayıcısı. Ağır xterm gövdesi yalnız pencere açıldığında lazy yüklenir.
import { lazy, Suspense } from "react";
import { useStore } from "../lib/store";
import { TR } from "../metin/tr";
import { Dialog } from "./ui";

const LazyTermLogBody = lazy(() => import("./TermLogViewerBody"));

export function TermLogViewer() {
  const target = useStore((s) => s.termlogViewer);
  const close = () => useStore.getState().set({ termlogViewer: null });
  return (
    <Dialog open={target !== null} onClose={close} title={TR.kayit.goruntuleyici} className="tlog-dialog">
      {target && (
        <Suspense fallback={<div className="tlog-body"><p className="meta">{TR.kayit.yukleniyor}</p></div>}>
          <LazyTermLogBody target={target} />
        </Suspense>
      )}
    </Dialog>
  );
}
