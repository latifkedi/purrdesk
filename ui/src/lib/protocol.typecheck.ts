// Tip denetimi (kontrol.cmd tsc'ye dahil): ControlResponse "ok" ile daralır.
import type { ControlResponse, ErrorCode, ErrorInfo, OkResponse } from "./protocol.gen";

export function describe(res: ControlResponse): string {
  if (res.ok) {
    const data: OkResponse["data"] = res.data;
    // @ts-expect-error başarılı yanıtta error alanı yok
    void res.error;
    return Object.keys(data).join(",");
  }
  const error: ErrorInfo = res.error;
  const code: ErrorCode = error.code;
  // @ts-expect-error hatalı yanıtta data alanı yok
  void res.data;
  return code;
}
