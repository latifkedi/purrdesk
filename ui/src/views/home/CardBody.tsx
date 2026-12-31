// Ana ekran kartının kayan gövdesi: yüksekliği satır yüksekliğinin katına iner, altta yarım satır kalmaz (ölçü CSS'te).
// Altta devamı varsa küçük bir ok görünür; satır sayısı zaten kartın başlığındadır.
import { ChevronDown } from "lucide-react";
import type { ReactNode } from "react";
import { Icon } from "../../components/ui";

export function CardBody({ children }: { children: ReactNode }) {
  return (
    <div className="home-card-body">
      <div className="home-card-scroll">
        {children}
        <span className="home-card-hint" aria-hidden="true"><Icon as={ChevronDown} size={14} /></span>
      </div>
    </div>
  );
}
