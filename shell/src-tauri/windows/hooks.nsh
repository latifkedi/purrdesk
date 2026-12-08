; Purrdesk (eski adı Masa) kurulum kancaları (K2). Tauri NSIS şablonu bu dosyayı !include eder.
; Hiçbir adım konsol penceresi açmaz: nsExec süreçleri gizli başlatır.
; Yollar (boşluk, İ/ş gibi karakterler) komut satırına tırnakla, PowerShell'e ortam değişkeniyle geçer.

; Varsayılan kurulum klasörü %USERPROFILE%\Purrdesk (Tauri'ninki %LOCALAPPDATA%\Purrdesk).
; Neden: Claude Desktop gibi MSIX paketli uygulamaların başlattığı hook'lar AppData altına yeni dosya
; yazınca Windows bunu pakete özel bir klasöre sanallaştırır; Purrdesk data\ altındaki yazıları göremez.
; 0.4.2 ad geçişi (Masa -> Purrdesk): kurulu bir Masa varsa (HKCU Software\Masa\Masa ya da %USERPROFILE%\Masa)
; YERİNDE yükseltilir: klasör taşınmaz, böylece data, kasa, ayarlar, .venv, hook/statusline yolları, görev
; zamanlayıcı ve kullanıcının yeniden adlandırdığı/sabitlediği kısayollar (hedefi masa.exe) aynen çalışır.
; Eski görünür kayıtlar (Uninstall\Masa, Software\Masa\Masa, Masa.lnk) NSIS_HOOK_POSTINSTALL'da tools\ad_gecisi.py ile temizlenir.
; Yalnız Purrdesk kaydı yoksa ve klasör Tauri varsayılanındaysa değiştirilir (kullanıcı seçimi ezilmez).
; Kayıt anahtarı şablondaki MANUPRODUCTKEY ("Software\${MANUFACTURER}\${PRODUCTNAME}") ile aynı olmalı.
; Tanımlar sınamada (tools/tests/test_hooks_nsis.py) geçici yollarla ezilebilir.
!ifndef PURRDESK_TAURI_VARSAYILAN
  !define PURRDESK_TAURI_VARSAYILAN "$LOCALAPPDATA\Purrdesk"
!endif
!ifndef PURRDESK_KAYIT
  !define PURRDESK_KAYIT "Software\Purrdesk\Purrdesk"
!endif
!ifndef MASA_ESKI_KAYIT
  !define MASA_ESKI_KAYIT "Software\Masa\Masa"
!endif
!ifndef MASA_ESKI_KLASOR
  !define MASA_ESKI_KLASOR "$PROFILE\Masa"
!endif
!ifndef PURRDESK_YENI_KLASOR
  !define PURRDESK_YENI_KLASOR "$PROFILE\Purrdesk"
!endif
!macro MASA_KLASOR_VARSAYILANI
  ${If} $INSTDIR == "${PURRDESK_TAURI_VARSAYILAN}"
    ReadRegStr $R9 HKCU "${PURRDESK_KAYIT}" ""
    ${If} $R9 == ""
      ReadRegStr $R9 HKCU "${MASA_ESKI_KAYIT}" ""
      ${If} $R9 != ""
      ${AndIf} ${FileExists} "$R9\.masa-kurulum"
        StrCpy $INSTDIR $R9
      ${ElseIf} ${FileExists} "${MASA_ESKI_KLASOR}\.masa-kurulum"
      ${OrIf} ${FileExists} "${MASA_ESKI_KLASOR}\masa.toml"
        StrCpy $INSTDIR "${MASA_ESKI_KLASOR}"
      ${Else}
        StrCpy $INSTDIR "${PURRDESK_YENI_KLASOR}"
      ${EndIf}
    ${EndIf}
  ${EndIf}
!macroend

; Sihirbazda dizin sayfası açılmadan önce (MUI .onGUIInit) — kullanıcı yeni varsayılanı görür ve değiştirebilir.
!define MUI_CUSTOMFUNCTION_GUIINIT MasaGuiInit
Function MasaGuiInit
  !insertmacro MASA_KLASOR_VARSAYILANI
FunctionEnd

; Çıkış kodları (/S kipinde otomasyon görür): 4 = kurulum klasörü reddedildi, 5 = Python ortamı hazırlanamadı,
; 6 = güncelleme adımı (guncelle.py) tamamlanamadı (ayrıntı data\kurulum\durum.json ve guncelleme.json).
Var MasaYol
Var MasaNeden
Var MasaUstMetin

; $INSTDIR'i denetler: $MasaYol = tam/uzun yol (sonda \ yok), $MasaNeden = "" (uygun) ya da ret nedeni.
; Reddedilen: sürücü kökü, kullanıcı klasörü ve üstü (C:\Users), Windows (ve altı), Program Files, Belgeler,
; Masaüstü, İndirilenler, AppData kökleri; git deposu; Masa'ya ait olmayan boş olmayan klasör.
; Masa'ya ait sayılan: .masa-kurulum (bu kurulumcu) ya da masa.toml (eski zip kurulumu, benimsenir).
Function MasaKlasorDenetle
  Push $R0
  Push $R1
  Push $R2
  StrCpy $MasaNeden ""
  System::Call 'kernel32::GetFullPathNameW(w "$INSTDIR", i ${NSIS_MAX_STRLEN}, w .R0, p 0) i .R2'
  ${If} $R2 = 0
    StrCpy $R0 $INSTDIR
  ${EndIf}
  System::Call 'kernel32::GetLongPathNameW(w R0, w .R1, i ${NSIS_MAX_STRLEN}) i .R2'
  ${If} $R2 > 0
  ${AndIf} $R2 < ${NSIS_MAX_STRLEN}
    StrCpy $R0 $R1
  ${EndIf}
  ${Do}
    StrCpy $R1 $R0 1 -1
    ${If} $R1 != "\"
    ${AndIf} $R1 != "/"
      ${Break}
    ${EndIf}
    StrCpy $R0 $R0 -1
  ${Loop}
  StrCpy $MasaYol $R0
  ${GetParent} "$PROFILE" $R2
  StrLen $R1 $R0
  ${If} $R1 <= 3
    StrCpy $MasaNeden "Sürücü kökü kurulum klasörü olamaz."
  ${ElseIf} $R0 == $PROFILE
  ${OrIf} $R0 == $R2
  ${OrIf} $R0 == $DOCUMENTS
  ${OrIf} $R0 == $DESKTOP
  ${OrIf} $R0 == "$PROFILE\Downloads"
  ${OrIf} $R0 == $APPDATA
  ${OrIf} $R0 == $LOCALAPPDATA
  ${OrIf} $R0 == $PROGRAMFILES
  ${OrIf} $R0 == $PROGRAMFILES64
  ${OrIf} $R0 == $WINDIR
    StrCpy $MasaNeden "Bu klasör kurulum için ayrılamaz; içinde ayrı bir 'Purrdesk' klasörü seçin."
  ${Else}
    StrLen $R1 "$WINDIR\"
    StrCpy $R1 $R0 $R1
    ${If} $R1 == "$WINDIR\"
      StrCpy $MasaNeden "Windows klasörüne kurulamaz."
    ${ElseIf} ${FileExists} "$R0\.git\*.*"
    ${OrIf} ${FileExists} "$R0\.git"
      StrCpy $MasaNeden "Bu klasör bir git deposu (geliştirici kopyası); boş bir klasör seçin."
    ${ElseIfNot} ${FileExists} "$R0\.masa-kurulum"
    ${AndIfNot} ${FileExists} "$R0\masa.toml"
      ; Masa'ya ait değilse boş olmalı (. ve .. dışında öğe yok)
      FindFirst $R1 $R2 "$R0\*.*"
      ${DoWhile} $R2 != ""
        ${If} $R2 != "."
        ${AndIf} $R2 != ".."
          StrCpy $MasaNeden "Klasör boş değil ve Purrdesk'e ait değil; boş ya da yeni bir klasör seçin."
          ${Break}
        ${EndIf}
        FindNext $R1 $R2
      ${Loop}
      FindClose $R1
    ${EndIf}
  ${EndIf}
  Pop $R2
  Pop $R1
  Pop $R0
FunctionEnd

; Sihirbazın dizin sayfası: uygunsuz klasörde "İleri" kapanır, sayfanın üst metninde neden yazar.
Function .onVerifyInstDir
  Call MasaKlasorDenetle
  Push $R0
  Push $R1
  FindWindow $R0 "#32770" "" $HWNDPARENT
  ${If} $R0 <> 0
    GetDlgItem $R1 $R0 1019 ; yalnız dizin sayfasında olan yol kutusu
    ${If} $R1 <> 0
      GetDlgItem $R1 $R0 1006
      ${If} $MasaUstMetin == ""
        System::Call 'user32::GetWindowTextW(p R1, w .s, i ${NSIS_MAX_STRLEN})'
        Pop $MasaUstMetin
      ${EndIf}
      ${If} $MasaNeden != ""
        SendMessage $R1 ${WM_SETTEXT} 0 "STR:$MasaNeden"
      ${Else}
        SendMessage $R1 ${WM_SETTEXT} 0 "STR:$MasaUstMetin"
      ${EndIf}
    ${EndIf}
  ${EndIf}
  Pop $R1
  Pop $R0
  ${If} $MasaNeden != ""
    Abort
  ${EndIf}
FunctionEnd

; Kurulum klasöründeki Masa süreçlerini durdurur: YALNIZ tam yol eşleşmesi (masa.exe, .venv ve runtime python(w)).
; Kök/kullanıcı klasörü gibi bir yol gelirse PowerShell tarafı da hiçbir şey yapmaz (ikinci kilit).
; derle.py kurulum derlemesinde windows\hazirla-yolu.nsh üretir (!define MASA_HAZIRLA_DIR "<yeni paketin tools kopyası>").
!ifndef MASA_HAZIRLA_DIR
  !include /NONFATAL "${__FILEDIR__}\hazirla-yolu.nsh"
!endif
!ifndef MASA_HAZIRLA_DIR
  !warning "MASA_HAZIRLA_DIR tanımsız (windows\hazirla-yolu.nsh yok): U2 öncesi kurulumlar güncellenirken hazırlık betiği bulunamazsa güncelleme durdurulur. Derlemeyi tools/derle.py --kurulum ile yapın."
!endif

!macro MASA_SURECLERI_DURDUR
  System::Call 'Kernel32::SetEnvironmentVariable(t "MASA_HEDEF", t "$INSTDIR")i'
  nsExec::Exec `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$$k=[IO.Path]::GetFullPath($$env:MASA_HEDEF).TrimEnd([char]92); if ($$k.Length -le 3 -or $$k -eq $$env:USERPROFILE.TrimEnd([char]92)) { exit 0 }; $$y=@(($$k+'\masa.exe'),($$k+'\.venv\Scripts\python.exe'),($$k+'\.venv\Scripts\pythonw.exe'),($$k+'\runtime\python\python.exe'),($$k+'\runtime\python\pythonw.exe')); Get-CimInstance Win32_Process | Where-Object { $$_.ProcessId -ne $$PID -and $$_.ExecutablePath -and ($$y -contains $$_.ExecutablePath) } | ForEach-Object { Stop-Process -Id $$_.ProcessId -Force -ErrorAction SilentlyContinue }"`
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  ; Sessiz kurulumda (/S) .onGUIInit çalışmaz: varsayılan burada düzeltilir; şablonun boş açtığı klasör geri alınır.
  ${If} ${Silent}
    StrCpy $R8 $INSTDIR
    !insertmacro MASA_KLASOR_VARSAYILANI
    ${If} $R8 != $INSTDIR
      RMDir $R8
      SetOutPath $INSTDIR
    ${EndIf}
  ${EndIf}
  ; /D ile gelen ya da sihirbazda denetimi atlatan yol: hiçbir dosya yazılmadan ve süreç durdurulmadan reddedilir.
  Call MasaKlasorDenetle
  ${If} $MasaNeden != ""
    DetailPrint "Purrdesk: kurulum klasörü reddedildi: $INSTDIR"
    MessageBox MB_ICONSTOP|MB_OK "Purrdesk bu klasöre kurulamaz:$\r$\n$MasaYol$\r$\n$MasaNeden" /SD IDOK
    SetErrorLevel 4
    Abort
  ${EndIf}
  DetailPrint "Purrdesk: açık Purrdesk (Masa) süreçleri kapatılıyor..."
  !insertmacro MASA_SURECLERI_DURDUR
  ; U2: güncelleme kipinde yeni dosyalar çıkarılmadan önce SQLite yedeği al, eski manifesti sakla, kullanıcı
  ; değişikliklerini yedekle. Betik YENİ paketten gelir ($PLUGINSDIR; derle.py MASA_HAZIRLA_DIR tanımlar), böylece
  ; U2 öncesi kurulumda (tools\guncelle.py yok) da çalışır; tanım yoksa kurulu betik kullanılır.
  ${If} $UpdateMode == 1
    StrCpy $R6 ""
    StrCpy $R7 ""
    ${If} ${FileExists} "$INSTDIR\runtime\python\python.exe"
      StrCpy $R6 "$INSTDIR\runtime\python\python.exe"
    ${ElseIf} ${FileExists} "$INSTDIR\.venv\Scripts\python.exe"
      StrCpy $R6 "$INSTDIR\.venv\Scripts\python.exe"
    ${EndIf}
    !ifdef MASA_HAZIRLA_DIR
      InitPluginsDir
      SetOutPath "$PLUGINSDIR\masa-hazirla"
      File "${MASA_HAZIRLA_DIR}\manifest.py"
      File "${MASA_HAZIRLA_DIR}\guncelle_sistem.py"
      File "${MASA_HAZIRLA_DIR}\guncelle_kutuk.py"
      File "${MASA_HAZIRLA_DIR}\kurulum_adim.py"
      File "${MASA_HAZIRLA_DIR}\guncelle.py"
      SetOutPath $INSTDIR
      StrCpy $R7 "$PLUGINSDIR\masa-hazirla\guncelle.py"
    !else
      ${If} ${FileExists} "$INSTDIR\tools\guncelle.py"
        StrCpy $R7 "$INSTDIR\tools\guncelle.py"
      ${EndIf}
    !endif
  ${EndIf}
  ; Python ya da betik bulunamazsa hazırlık SESSİZCE atlanmaz: yedeksiz üzerine yazmak kullanıcı verisini riske atar.
  ; Güvenli davranış: hiçbir dosya yazılmadan güncelleme durdurulur (çıkış 7); bozuk kurulum için kaldırıp (veri
  ; korunur) yeniden kurmak yönlendirilir.
  ${If} $UpdateMode == 1
  ${AndIf} $R6 == ""
    DetailPrint "Purrdesk: güncelleme durduruldu: kurulumda Python bulunamadı (runtime\python ve .venv yok)"
    MessageBox MB_ICONSTOP|MB_OK "Purrdesk güncellemesi durduruldu: mevcut kurulumda Python bulunamadı, yedek alınamıyor.$\r$\nVerinizi korumak için hiçbir dosya değiştirilmedi.$\r$\nÇözüm: Purrdesk'i Kaldır (veri silme seçeneğini işaretlemeyin) ve yeni sürümü yeniden kurun." /SD IDOK
    SetErrorLevel 7
    Abort
  ${EndIf}
  ${If} $UpdateMode == 1
  ${AndIf} $R7 == ""
    DetailPrint "Purrdesk: güncelleme durduruldu: hazırlık betiği bulunamadı"
    MessageBox MB_ICONSTOP|MB_OK "Purrdesk güncellemesi durduruldu: güncelleme hazırlık betiği bulunamadı, yedek alınamıyor.$\r$\nHiçbir dosya değiştirilmedi." /SD IDOK
    SetErrorLevel 7
    Abort
  ${EndIf}
  ${If} $UpdateMode == 1
  ${AndIf} $R6 != ""
  ${AndIf} $R7 != ""
    DetailPrint "Purrdesk: güncelleme öncesi yedek ve manifest kaydı alınıyor..."
    nsExec::ExecToLog '"$R6" -I -X utf8 "$R7" --hedef "$INSTDIR" --hazirla --zorla --surum "${VERSION}"'
    Pop $0
    ${If} $0 != 0
      DetailPrint "Purrdesk: güncelleme hazırlığı tamamlanamadı (çıkış $0)"
      MessageBox MB_ICONEXCLAMATION|MB_OK "Purrdesk güncelleme öncesi hazırlık tamamlanamadı (çıkış $0).$\r$\nAyrıntı: $INSTDIR\data\kurulum\guncelleme.json" /SD IDOK
      SetErrorLevel 6
      Abort
    ${EndIf}
  ${EndIf}
!macroend

; Dosyalar kopyalandıktan sonra çevrimdışı adımlar: işaret dosyası, gömülü Python, .venv, wheel kurulumu.
; Adım durumu data\kurulum\durum.json'a yazılır; yarıda kalırsa kurulum yeniden çalıştırılınca kaldığı yerden sürer.
; Uygulamalar listesi kaydı ve kısayollar bu kancadan önce yazıldığı için Abort sonrası da kaldırılabilir/onarılabilir.
!macro NSIS_HOOK_POSTINSTALL
  ; U2: yalnız güncelleme kipinde yetim dosyaları temizle ve durumu mühürle (tazeleme/onarım kurulumunda çalışmaz).
  ${If} $UpdateMode == 1
    ${If} ${FileExists} "$INSTDIR\tools\guncelle.py"
    ${AndIf} ${FileExists} "$INSTDIR\runtime\python\python.exe"
    ${AndIf} ${FileExists} "$INSTDIR\manifest.json"
      DetailPrint "Purrdesk: korumalı güncelleme tamamlanıyor..."
      nsExec::ExecToLog '"$INSTDIR\runtime\python\python.exe" -I -X utf8 "$INSTDIR\tools\guncelle.py" --hedef "$INSTDIR" --yerinde --surum "${VERSION}" --zorla'
      Pop $0
      ${If} $0 != 0
        DetailPrint "Purrdesk: güncelleme tamamlanamadı (çıkış $0)"
        MessageBox MB_ICONEXCLAMATION|MB_OK "Purrdesk güncellemesi tamamlanamadı (çıkış $0).$\r$\nKurulumu tekrar çalıştırın (onarım kipi kaldığı yerden sürer).$\r$\nAyrıntı: $INSTDIR\data\kurulum\guncelleme.json" /SD IDOK
        SetErrorLevel 6
        Abort
      ${EndIf}
    ${EndIf}
  ${EndIf}
  ; 0.4.2 ad geçişi: bu klasörü gösteren eski Masa kaydı (Uygulamalar listesi, kurulum yolu) ve Masa.lnk kısayolları
  ; temizlenir; iki uygulama görünmez. Yeni kayıt ve Purrdesk.lnk şablon tarafından bu kancadan önce yazıldı; Python
  ; adımı yarıda kalsa da eski girdi kalmaz. İdempotent; ayrı bir Masa kurulumunun kayıtlarına dokunmaz. Hata ölümcül değil.
  ${If} ${FileExists} "$INSTDIR\tools\ad_gecisi.py"
    DetailPrint "Purrdesk: eski Masa kayıtları ve kısayolları temizleniyor..."
    nsExec::ExecToLog '"$INSTDIR\runtime\python\python.exe" -I -X utf8 "$INSTDIR\tools\ad_gecisi.py" --hedef "$INSTDIR" --masaustu "$DESKTOP" --programlar "$SMPROGRAMS"'
    Pop $0
    ${If} $0 != 0
      DetailPrint "Purrdesk: eski Masa kayıtlarının temizliği tam bitmedi (çıkış $0); Uygulamalar listesinde eski Masa girdisi kalmışsa kurulumu tekrar çalıştırın."
    ${EndIf}
  ${EndIf}
  DetailPrint "Purrdesk: Python ortamı hazırlanıyor (bir dakika sürebilir)..."
  nsExec::ExecToLog '"$INSTDIR\runtime\python\python.exe" -I -X utf8 "$INSTDIR\tools\kurulum_adim.py" kur --hedef "$INSTDIR" --surum "${VERSION}"'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Purrdesk: kurulum adımı tamamlanamadı (çıkış $0)"
    ${If} $0 == 3
      StrCpy $1 "Bu klasörde başka bir Purrdesk kurulumu sürüyor; o bitince kurulumu tekrar çalıştırın."
    ${Else}
      StrCpy $1 "Kurulum dosyasını (Purrdesk-Setup) tekrar çalıştırın; kaldığı yerden devam eder."
    ${EndIf}
    MessageBox MB_ICONEXCLAMATION|MB_OK "Purrdesk'in Python ortamı hazırlanamadı (çıkış $0).$\r$\n$1$\r$\nAyrıntı (adım günlüğü): $INSTDIR\data\kurulum\durum.json" /SD IDOK
    SetErrorLevel 5
    Abort
  ${EndIf}
!macroend

; Kaldırma (K3: tools\kaldir.py): süreçler, hook'lar, statusline, görev, kısayollar, .venv, runtime, (isteğe bağlı) data.
; Güncelleme kipinde (eski sürüm yeni kurulumdan önce kaldırılırken) atlanır: hook ve ayarlar korunur.
; psutil .venv içinde olduğundan gömülü python .venv site-packages'ı sys.path'e ekleyerek çağrılır (.venv python'u kendi dosyalarını kilitlerdi).
!macro NSIS_HOOK_PREUNINSTALL
  ${If} $UpdateMode <> 1
  ${AndIf} ${FileExists} "$INSTDIR\tools\kaldir.py"
  ${AndIf} ${FileExists} "$INSTDIR\.masa-kurulum"
    StrCpy $1 ""
    ${If} $DeleteAppDataCheckboxState = 1
      StrCpy $1 "--veri-sil"
    ${EndIf}
    StrCpy $2 "$INSTDIR\runtime\python\python.exe"
    ${IfNot} ${FileExists} "$2"
      StrCpy $2 "$INSTDIR\.venv\Scripts\python.exe"
    ${EndIf}
    ; -I: kullanıcının hiçbir PYTHON* değişkeni (PYTHONPATH/HOME/STARTUP/WARNINGS...), kullanıcı site'ı ve çalışma klasörü
    ; (gölge modül) etkilemez; .venv site-packages yalnız argümanla sys.path'e eklenir (dış PYTHONPATH birleştirilmez).
    DetailPrint "Purrdesk: hook, kısayol ve çalışma ortamı temizleniyor..."
    nsExec::ExecToLog `"$2" -I -X utf8 -c "import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); runpy.run_path(sys.argv.pop(1), run_name='__main__')" "$INSTDIR\.venv\Lib\site-packages" "$INSTDIR\tools\kaldir.py" --hedef "$INSTDIR" --sessiz $1`
    Pop $0
    ; 0 tamam, 3 uyarılı tamam (kilitli dosya yeniden başlatmada silinir), 2 güvenlik kilidi reddi, 1 hata
    ${If} $0 == 2
      MessageBox MB_ICONEXCLAMATION|MB_OK "Purrdesk kaldırıcı bu klasörü güvenli bulmadı; ayarlar ve hook'lar olduğu gibi bırakıldı." /SD IDOK
    ${ElseIf} $0 != 0
    ${AndIf} $0 != 3
      MessageBox MB_ICONEXCLAMATION|MB_OK "Purrdesk temizliği tam bitmedi (çıkış $0). Kalan dosyalar elle silinebilir." /SD IDOK
    ${EndIf}
  ${Else}
    !insertmacro MASA_SURECLERI_DURDUR
  ${EndIf}
!macroend
