// Açılış teması: ilk boyamadan önce <html data-theme> koyar (yanlış tema yanıp sönmez). CSP "script-src 'self'"
// satır içi betiğe izin vermediği için ayrı dosya. Anahtar ve kurallar src/lib/theme.ts ile aynı.
(function () {
  var pref = "system";
  try {
    var v = window.localStorage.getItem("masa.theme");
    if (v === "light" || v === "dark") pref = v;
  } catch (e) {
    /* özel kip / erişim yok: sistem teması */
  }
  var light = pref === "light";
  if (pref === "system") {
    try {
      light = window.matchMedia("(prefers-color-scheme: light)").matches;
    } catch (e) {
      light = false;
    }
  }
  document.documentElement.setAttribute("data-theme", light ? "light" : "dark");
})();
