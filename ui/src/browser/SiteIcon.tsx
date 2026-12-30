// Site simgesi: kabuğun verdiği PNG; yoksa alan adının ilk harfi ya da dünya simgesi.
import { EyeOff, Globe } from "lucide-react";
import { Icon } from "../components/ui";
import { faviconFor, isFaviconData } from "./favicons";
import { normalizeHost } from "./url";

export function SiteIcon({ url, favicon, incognito, size = 14, letter }: {
  url: string; favicon?: string | null; incognito?: boolean; size?: number; letter?: boolean;
}) {
  const src = favicon ?? faviconFor(url);
  if (incognito && !isFaviconData(favicon)) return <Icon as={EyeOff} size={size} />;
  if (isFaviconData(src)) return <img className="site-icon" src={src} width={size} height={size} alt="" aria-hidden="true" draggable={false} />;
  const host = normalizeHost(url).replace(/^www\./, "");
  if (letter && host) return <span className="site-letter" aria-hidden="true">{host[0].toLocaleUpperCase("tr-TR")}</span>;
  return <Icon as={Globe} size={size} />;
}
