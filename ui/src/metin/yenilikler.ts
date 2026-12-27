// Uygulama içi "Yenilikler": sürüm başına kısa maddeler (ayrıntı CHANGELOG.md'de). En yeni sürüm üstte.
export interface ReleaseNote { version: string; items: { tr: string; en: string }[] }

export const RELEASE_NOTES: readonly ReleaseNote[] = [
  {
    version: "0.7.7",
    items: [
      { tr: "Değişiklikler penceresine projenin test komutunu ekle: worktree'yi birleştirmeden önce tek düğmeyle çalıştır, düşerse ajana düzelttir.",
        en: "Add your project's test command to the Changes window: run it with one button before merging a worktree, and let the agent fix a failure." },
      { tr: "Otomatik hesap geçişi, limiti sıfırlanan hesaba geri dönebilir; iki hesapla uzun oturumlar durmaz.",
        en: "Automatic switching can return to an account whose limit has reset, so long sessions with two accounts keep going." },
      { tr: "\"Sıfırlanınca sürdür\" gerçekten dolan limitin saatini bekler.",
        en: "\"Resume at reset\" waits for the limit that is actually full." },
      { tr: "Yan yana araç çalıştıran ajanın \"izin bekliyor\" uyarısı erken kaybolmaz.",
        en: "An agent's \"waiting for permission\" notice no longer disappears early when tools run in parallel." },
    ],
  },
  {
    version: "0.7.6",
    items: [
      { tr: "Başka bir program dosyayı o an tutuyorsa kasa, not, içe aktarma ve kurulum kayıtların eski ya da boş hâliyle ezilmez.",
        en: "If another program holds a file at that moment, your passwords, notes, imports and setup answers are not overwritten with an old or empty copy." },
      { tr: "Her ajan rutinine kendi hesabını seçebilirsin.",
        en: "You can choose an account for each agent routine." },
      { tr: "Çöken tarayıcı sekmesinde Yenile sayfayı gerçekten yeniden açar; silinen geçmiş geri gelmez.",
        en: "Reload on a crashed browser tab really opens the page again, and deleted history does not come back." },
      { tr: "Sohbet görünümünden giden istem, terminalde göndermediğin yazıya sessizce eklenmez.",
        en: "A prompt sent from the chat view is not added silently to unsent text in the terminal." },
      { tr: "Son düzen geri yüklenince ayarladığın bölme boyutları da geri gelir.",
        en: "Restoring the last layout also brings back the pane sizes you set." },
    ],
  },
  {
    version: "0.7.5",
    items: [
      { tr: "Rutinler artık Claude'u gerçekten çalıştırır: istemini ve klasörünü ver; bitince haber gelir, yanıtı geçmişte okur, konuşmayı terminalde sürdürürsün. İstersen klasördeki dosyaları sormadan düzenleyebilen (silebilen) seçeneği seç.",
        en: "Routines now really run Claude: give it a prompt and a folder; you are told when it finishes and its answer is in the history, where you can resume the conversation in a terminal. You can pick the option that edits (and can delete) files in the folder without asking." },
      { tr: "Ekranda geçen \"limit doldu\" sözü artık çalışan işi başka hesaba taşımaz, istem sırasını durdurmaz.",
        en: "Text on the screen saying \"limit reached\" no longer moves a running job to another account or holds the prompt queue." },
      { tr: "Yeni worktree açarken .env dosyalarını kopyalayabilirsin.",
        en: "You can copy .env files when you create a worktree." },
      { tr: "Git yeni dosyaları gizleyecek biçimde ayarlıysa bile worktree silinirken kaydedilmemiş yeni dosyalar korunur.",
        en: "Uncommitted new files are kept when a worktree is removed, even if Git is set to hide them." },
      { tr: "Başlatma şablonları düzenlenebilir, hazır olanlar kopyalanabilir.",
        en: "Launch templates can be edited, and built-in ones can be copied." },
    ],
  },
  {
    version: "0.7.4",
    items: [
      { tr: "Limit dolunca \"Sıfırlanınca sürdür\"e bas: oturum, limit sıfırlanınca aynı terminalde kendiliğinden sürer. Purrdesk açık kalmalı.",
        en: "When you reach the limit, press \"Resume at reset\": the session continues by itself in the same terminal once the limit resets. Keep Purrdesk open." },
      { tr: "Değişiklikler penceresinde çakışmayı ya da commit kancasının reddini tek düğmeyle ajana gönder.",
        en: "In the Changes window, send conflicts or a commit hook's refusal to the agent with one button." },
      { tr: "Ajana giden istem, terminale yazıp göndermediğin metnin sonuna eklenmez; önce sorulur.",
        en: "A prompt sent to an agent is not added to unsent text in the terminal; you are asked first." },
    ],
  },
  {
    version: "0.7.3",
    items: [
      { tr: "Worktree birleştirme artık başkasının işine dokunmaz: ajanın o sırada hazırladığı dosyalar ve git'in izlemediği dosyalar (.env gibi) korunur.",
        en: "Merging a worktree no longer touches anything else: files an agent is staging meanwhile and files Git does not track (like .env) are kept." },
      { tr: "Açılışta araçlar yoklanırken uygulama beklemez; o arada değiştirdiğin ayar geri dönmez.",
        en: "The app no longer waits while tools are checked at startup, and a setting you change meanwhile stays changed." },
      { tr: "Ekranda okuduğun sonuç \"seni bekliyor\" olarak kalmaz.",
        en: "A result you have read on screen no longer stays marked as waiting for you." },
      { tr: "/clear sonrası sekme ve geçmiş, sonraki isteminle adlanır.",
        en: "After /clear, the tab and its history entry are named after your next prompt." },
    ],
  },
  {
    version: "0.7.2",
    items: [
      { tr: "Değişiklikler penceresi terminalin altındaki çubuktan açılır: dosyaları gör, commit'le, ana dala birleştir ya da ana daldaki yenilikleri al.",
        en: "The Changes window opens from the bar under a terminal: see the files, commit, merge into the main branch or bring in what is new there." },
      { tr: "Diff'te satır numarasına tıkla, not yaz; notların hepsi tek istemle ajana gider.",
        en: "Click a line number in a diff and write a note; all notes go to the agent as one prompt." },
      { tr: "Dosyayı terminale ya da sohbet kutusuna sürükle: yolu yazılır. Ekran görüntüsünü Ctrl+V ile Claude'a ekle.",
        en: "Drag a file onto a terminal or the chat box to write its path. Add a screenshot to Claude with Ctrl+V." },
      { tr: "Biten terminali yerinde yeniden aç ya da oturumu sürdür. Codex oturumları da geçmişten ve yeniden başlatınca sürer.",
        en: "Reopen a finished terminal in place or resume its session. Codex sessions also continue from the history and after a restart." },
      { tr: "Sohbet kutusunda \"/\" yazınca kendi komutların ve skill'lerin de önerilir.",
        en: "Typing \"/\" in the chat box also suggests your own commands and skills." },
    ],
  },
  {
    version: "0.7.1",
    items: [
      { tr: "Worktree: birleştirmeden önce çakışma önizlemesi, uygulama içinden birleştirme, node_modules ve .venv bağlama.",
        en: "Worktrees: conflict preview before merging, merging inside the app, linking node_modules and .venv." },
      { tr: "Bütün kısayollar Ayarlar > Kısayollar'dan değişir; Purrdesk'i her yerden öne getiren isteğe bağlı kısayol var.",
        en: "Every shortcut can be changed in Settings > Shortcuts; an optional global shortcut brings Purrdesk to the front." },
      { tr: "Rutinlerde saat ve gün seçimi: cron bilmek gerekmez.", en: "Pick a time and days for routines: no cron needed." },
      { tr: "Yol alanlarında Gözat düğmesi.", en: "Browse buttons for path fields." },
    ],
  },
  {
    version: "0.7.0",
    items: [
      { tr: "Yenilenen siyah beyaz tasarım ve kurulum adımları.", en: "A refreshed black-and-white design and first-run setup." },
      { tr: "Sohbet görünümünde istem kuyruğu: ajan çalışırken sıradakini yaz.", en: "Prompt queue in the chat view: write the next prompt while the agent works." },
      { tr: "Worktree'yi uygulamadan oluştur, içinde ajan aç, değişiklikleri gör.", en: "Create a worktree in the app, open an agent in it and see its changes." },
      { tr: "Proje başına varsayılan hesap.", en: "A default account per project." },
    ],
  },
];
