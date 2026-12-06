// Gerçek daemon testleri: daemon Origin allow-list'inde yalnız 5173 var. Paralel e2e'de UI başka portta koşunca
// (playwright.config.ts) test sürecinde o Origin'i ekleyip daemon'u aynı şekilde çalıştırır; ürün kodu değişmez.
const uiPort = process.env.MASA_UI_PORT ?? "5173";
const code = "import os,runpy;import masa_daemon.auth as a;"
  + "a.ALLOWED_ORIGINS=a.ALLOWED_ORIGINS|{'http://127.0.0.1:'+os.environ['MASA_UI_PORT']};"
  + "runpy.run_module('masa_daemon',run_name='__main__',alter_sys=True)";
export const DAEMON_RUN: string[] = uiPort === "5173" ? ["-m", "masa_daemon"] : ["-c", code];
