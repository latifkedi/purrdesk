// P33: yüzde + kesinlik etiketi (resmî / ölçülen / tahmini) ya da "bilinmiyor".
import type { QuotaCell } from "../lib/quota";
import { TR } from "../metin/tr";

export function QuotaValue({ cell, title }: { cell: QuotaCell; title?: string }) {
  if (cell.unknown) {
    return <b className="quota-unknown" title={title ?? TR.kota.bilinmiyorIpucu}>{cell.text}</b>;
  }
  return (
    <>
      <b className="mono">{cell.text}</b>
      <span className="quota-cert" data-certainty={cell.label} title={TR.kota.etiketIpucu}>{cell.label}</span>
    </>
  );
}
