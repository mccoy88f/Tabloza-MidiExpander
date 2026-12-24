# Piano di revisione — Tabloza MidiExpander v3.4

Data: 24/12/2026 · Base: v3.3.0 (`ce7e6ce`) + branch `fix/aggiornamento-systemd-run`

Revisione completa del progetto: backend, script, frontend (pannello e kiosk), allineamento al
design system di Tabloza.live (regole ux-lint, `docs/game-develop-guide.md`,
`packages/tabloza-game-ui/src/ui/tokens.css`) e verifica delle funzioni esistenti.

Gravità: **A** alta · **M** media · **B** bassa.

---

## Fase 0 — Già fatto (commit locale `00e237e`, non pubblicato)

- [x] L'aggiornamento dal pannello gira in un'unità systemd separata (`systemd-run --unit=tabloza-update`): prima veniva ucciso da `systemctl stop tabloza-web` e lasciava il pannello spento.
- [x] Il frontend attende la nuova versione dopo l'aggiornamento (fino a 10 min).
- [x] `midi_ws_server` esce al SIGTERM (prima systemd attendeva 90 s e poi usava SIGKILL).
- [x] Pi ripristinato: v3.3.0 installata, tutti i servizi attivi.

> Nota: il primo aggiornamento dopo la pubblicazione va fatto via SSH (`sudo tabloza-update`),
> perché il pannello installato usa ancora il codice vecchio.

---

## Fase 1 — Sicurezza e integrità (A) — prima di tutto

| # | Problema | Dove | Correzione |
|---|---|---|---|
| 1.1 | **Chiunque in LAN si autentica aprendo `/kiosk`**: ottiene una sessione valida, e da lì può anche caricare uno ZIP che gira come root. Il logout non cancella `session["kiosk"]`. *Verificato.* | `app.py:121`, `:135`, logout `:200` | Kiosk auto-autenticato solo da `127.0.0.1`/`::1`. Da remoto richiede il login (oppure un PIN kiosk). Il logout fa `session.clear()`. |
| 1.2 | **Aggiornamento offline distruttivo**: se `git fetch` fallisce esegue `rm -rf /opt/tabloza` e poi un clone, che senza rete fallisce. *Verificato.* | `tabloza-update.sh:28-31`, `install.sh:61` | In caso di fetch fallito, interrompere senza cancellare nulla. Reinstallazione pulita solo con un flag esplicito. |
| 1.3 | **Servizi lasciati spenti** se apt, pip, rtpmidid o TLS falliscono dopo lo stop (`set -e`). | `install.sh:76`, `:155-165` | `trap` che riavvia i servizi all'uscita. pip solo se il modulo manca. |
| 1.4 | `/run/tabloza` è condivisa da web e orchestrator senza `RuntimeDirectoryPreserve`: fermarne uno cancella i file di stato dell'altro. | `systemd/*.service` | `RuntimeDirectoryPreserve=yes`, oppure una sottocartella per servizio. |
| 1.5 | "Connetti a rete salvata" dal kiosk cancella il profilo (password compresa) e ritenta come rete aperta. | `kiosk.js:~962`, `wifi_utils.py:511-540` | `nmcli connection up <profilo>` senza cancellare. Endpoint dedicato. |
| 1.6 | Nomi SF2 non validati in `select` e `default` (path traversal, 500 con nomi non stringa). | `app.py:555`, `:597` | Validazione con `SAFE_FILENAME` e controllo di appartenenza alla cartella SF2. |
| 1.7 | `wifi/saved/delete` può cancellare qualunque profilo NM (Ethernet, hotspot). | `wifi_utils.py:607` | Solo profili `802-11-wireless` non gestiti da Tabloza. |
| 1.8 | XSS: SSID, nomi SF2 e dispositivi finiscono in `innerHTML`. `escapeHtml` non protegge gli attributi. | `kiosk.js:435`, `:490-510`; `app.js:898`, `:172` | `textContent`/`createElement`; escape anche di `"` e `'`. |
| 1.9 | Password predefinite (`tabloza`, `tabloza-hotspot`), nessun limite ai tentativi di login, password hotspot esposta in `/api/status`. | `install.sh`, `app.py` | Cambio obbligatorio al primo accesso, rate limit sul login, hotspot configurabile e non esposto. |
| 1.10 | WSS MIDI senza controllo `Origin`: qualunque pagina aperta in LAN può suonare. | `midi_ws_server.py` | Allowlist Origin (tabloza.live, host locale). |

---

## Fase 2 — Kiosk: funzioni rotte (A/M)

| # | Problema | Dove | Correzione |
|---|---|---|---|
| 2.1 | Lo slider del gain SF2 invia `synth_gain`, il server legge `gain`: **non ha effetto** e risponde comunque 200. | `kiosk.js:602-605` | `POST /api/synth-gain {gain}`. |
| 2.2 | La lista delle connessioni MIDI legge campi inesistenti e un id assente: mostra sempre "Nessuna connessione". | `kiosk.js:328-332` | Allineare al contratto di `/api/status`. |
| 2.3 | Lo swipe su `document` cambia pagina mentre trascini uno slider. Il pull-to-refresh scatta scorrendo una card. | `kiosk.js:44-140` | Ignorare input, select e modali; controllare `scrollTop` della card. |
| 2.4 | Sotto 650 px di altezza le card si sovrappongono (480×272). | `kiosk.css:654-670` | `.kiosk-card{flex:0 0 auto}` e scroll della pagina. |
| 2.5 | Le azioni non controllano `res.ok`: mostrano successo anche con 401 o 500. Riavvio, hotspot e Wi-Fi off partono senza conferma. | `kiosk.js:452-1030` | Helper `api()` condiviso con `app.js`; conferme con modale. |
| 2.6 | 3 `</div>` di troppo; versione fissa `v3.2.0`. | `kiosk.html:205`, `:249-295` | Correggere il markup; versione da `/api/version`. |

---

## Fase 3 — Design system Tabloza (estetica, barra superiore, logo)

**Stato attuale (screenshot a 1280 px):** logo e "barra" ci sono, ma la barra è una riga dentro una
colonna da 600 px (`style.css:58`), il login non ha barra, e su PC restano due bande vuote ai lati.

ux-lint gira solo sul monorepo React di Tabloza.live: qui si **applicano le sue regole**, con un piccolo
script di controllo (vedi 3.10).

| # | Intervento | Riferimento Tabloza.live |
|---|---|---|
| 3.1 | **`tokens.css` unico** per pannello, kiosk e setup-sing: colori semantici (fg, muted, bg, surface 1-3, line, danger, success, warning, info), marchio e striscia, **accento dispositivi `#14b8a6` / fg `#5eead4` / solid `#0d9488`** (ora c'è `#2dd4bf`), raggi `.5/.75/1/1.5rem`, ombre. Hex ammessi solo qui. | `tabloza-game-ui/src/ui/tokens.css:22-94` |
| 3.2 | **Un solo `fonts.css`** (oggi gli `@font-face` sono triplicati). DM Sans per il corpo, Outfit per titoli e pulsanti, Chakra Petch per chip e numeri (tabular-nums). | `tabloza-game-ui/src/fonts/fonts.css` |
| 3.3 | **Barra superiore a tutta larghezza** (solo nel pannello, dopo il login): sticky, z 30, fondo bg all'88% con blur 12, bordo basso, **striscia multicolore 2px con opacità .7**. Interno max 104rem, padding `.625rem 1rem` (da 1024px `.75rem 1.75rem`). A sinistra mark e wordmark, più chip di stato (online, SF2, versione). A destra un menu account con lingua, guida ed Esci. | `AdminEventBar.tsx`, `admin-panel.css:427`, `:745-775`; guida 943-960 |
| 3.4 | **Login come quello del Companion desktop** (scelto dall'utente): pagina centrata senza barra, card max 440px, padding 32/28, contenuto centrato. Dall'alto: lockup MidiExpander alto 40px, titolo «Accedi al tuo MidiExpander», testo che spiega che **è la password del dispositivo, non quella dell'account Tabloza**, e dove si trova (predefinita `tabloza` alla prima installazione, si cambia da Sistema → Sicurezza). Poi il campo password con label e il pulsante Accedi; errore in colore danger (`role=alert`). Sotto, un link «Password dimenticata?» che apre le istruzioni di reset (da SSH: `sudo tabloza-reset-password`, script nuovo). Selettore della lingua discreto in un angolo. | `tools/companion-desktop/src/renderer/src/App.tsx:609-633`, `assets/main.css:575-607` |
| 3.5 | **Pulsanti** `.btn` con varianti primary, secondary, danger e subtle; altezze 32/40/48; raggio .75rem; Outfit 600; in caricamento uno spinner al posto dell'icona, con l'etichetta invariata. | `ui/Button.tsx:34-50`, guida 2268-2295 |
| 3.6 | **Campi e impostazioni**: `SettingRow` con toggle (mai caselle per i sì/no), un solo stile per select e slider, salvataggio automatico. | `ui/Field.tsx`, guida 2232 |
| 3.7 | **Niente dialoghi nativi**: eliminare circa 10 `confirm` e 1 `alert` in app.js e 11 `alert` in kiosk.js. Al loro posto una modale comune (foglio dal basso sotto 640px, centrata sopra; Esc e clic fuori; il pulsante principale per ultimo) e un toast in alto al centro. | `ui/Modal.tsx`, `native-dialogs.mjs` |
| 3.8 | **Icone Phosphor regular** (vendorizzate in SVG sprite) al posto delle emoji, anche nelle tab del kiosk e in `i18n.js`. | regole panelEmoji / panelIconWeight |
| 3.9 | **Sfocature** solo 12px (barre), 8px (veli), 24px (coperture). Card e menu mai sfocati (`style.css:693` lo viola). | ux-lint, regola blur |
| 3.10 | `tools/ux-check.sh` (lanciato nei test): fallisce se trova `confirm(`/`alert(`/`prompt(`, hex fuori da `tokens.css`, emoji in HTML/JS/i18n, o `user-scalable=no`. | traduzione vanilla di ux-lint |

---

## Fase 4 — Layout responsive (cellulare ↔ PC)

Struttura a sezioni al posto della colonna unica: **Stato · Audio · Synth · MIDI · SoundFont · Rete · Sistema**.

| Larghezza | Layout |
|---|---|
| < 640px (telefono) | Barra superiore compatta, una colonna, **barra di navigazione in basso** (4 sezioni + "Altro", tab min 3.5rem), modali come foglio dal basso, safe-area iOS. |
| 640–1023px (tablet) | Barra in basso o in alto, griglia a 2 colonne per le card. |
| ≥ 1024px (PC) | **Barra laterale come il pannello animatore** (scelta dell'utente): 15rem, 4.25rem quando è chiusa; contenuto max 104rem, griglia impostazioni a 2 colonne, 3 da 1440px per lo Stato. |

- Breakpoint Tailwind: 640, 768, 1024, 1280.
- Nomi lunghi (SF2, SSID) con `min-width:0` ed ellissi.
- Kiosk: resta dedicato al display 4.3" (800×480), ma usa gli stessi token e componenti.

---

## Fase 5 — Robustezza frontend, i18n, accessibilità (M)

- **Polling**: oggi `/api/status` ogni 2 s (0,8 s durante i caricamenti) e `/api/wifi/saved` a ogni giro; console e statistiche ogni 2 s. Passare a `setTimeout` concatenato, fermarlo quando la scheda è nascosta, aggiornare il Wi-Fi solo su evento o ogni 30 s, e non ricostruire il DOM se i dati non cambiano. Lato server, cache di 2–5 s su `/api/status` (oggi web: 85 s di CPU in 4 min).
- **401**: una password sbagliata al login, o una "password attuale errata" nel cambio password, oggi riportano al login con "autenticazione richiesta". Escludere questi endpoint, o rispondere 400/403.
- `refreshAll()` doppio al cambio lingua; `try/catch` mancanti in SF2, logout e console.
- **i18n**: il kiosk non chiama `applyI18n()` e ha i testi fissi in italiano; 10 chiavi mancano in `en`; testi fissi in `app.js:638-643`; errori del backend solo in italiano (passare a codici di errore).
- **Cache-busting**: `?v=` iniettato dal server con la VERSION (oggi CSS 4.0.0 e JS 3.2.0).
- **Accessibilità**: togliere `user-scalable=no`; label sui campi (non solo placeholder); `:focus-visible` (outline 2px, offset 2px) e niente `outline:none`; righe cliccabili come `<button>`; modali con `role="dialog"`, `aria-modal` e focus trap; tab con `aria-selected`; contrasto (bianco su danger 3,7:1 → usare danger-solid `#dc2626`); target ≥ 40px.

---

## Fase 6 — Backend: problemi medi

| # | Problema | Correzione |
|---|---|---|
| 6.1 | Il riavvio del synth trova subito la porta del vecchio FluidSynth e risponde "pronto" troppo presto. | Attendere un PID nuovo. |
| 6.2 | `apply_volume` cancella il flag di reload; segnali ravvicinati si perdono (`midi_utils.py:705`). | Coda di comandi. |
| 6.3 | `config.json` e i JSON di stato scritti senza lock e non in modo atomico. | File temporaneo + `os.replace` + `flock`. |
| 6.4 | **Bluetooth** configurato solo per l'utente `pi`: su questo Pi (utente `antonello`) i drop-in mancano. *Verificato.* | Usare l'utente con UID 1000. |
| 6.5 | Upload SF2: `/tmp` è tmpfs da 1,9 GB con un limite di 2 GB; nessun controllo dello spazio; `.SF2` maiuscolo invisibile. | Temporaneo su disco, rename atomico, estensione case-insensitive. |
| 6.6 | HDMI non pronto all'avvio: ripiega sul jack e il volume non viene applicato. *Dai log.* | Ritentare la card preferita; volume sulla card effettiva. |
| 6.7 | DHCP sul cavo se il router tarda oltre 25 s (e con "Forza LAN diretto" anche su una rete con router). | Sondare se c'è un DHCP esistente; avviso in UI. |
| 6.8 | Monitor Wi-Fi: con hotspot attivo non ritenta le reti note; profili con spazi nel nome; lock orfano. | Retry quando non ci sono client; `while read`; lock con PID. |
| 6.9 | Aggiornamento ZIP: non riavvia midi-ws, non reinstalla unit e script, nessun rollback. | Staging + fase di install comune. |
| 6.10 | 500 su input non validi e su `TimeoutExpired`. | Validazione + errorhandler JSON. |
| 6.11 | `.deb` di rtpmidid senza checksum; `/etc/asound.conf` sovrascritto; l'uninstall lascia file; redirect :443 single-thread. | SHA256 fissati; drop-in; pulizia; `ThreadingHTTPServer`. |

---

## Fase 6b — Audio USB e diagnostica (dal guasto del 24/12)

| # | Problema | Correzione |
|---|---|---|
| 6b.1 | **FluidSynth resta muto se la scheda USB si scollega e si ricollega** (dongle KTMicro: 10 ricollegamenti al boot, poi uno alle 13:06). Il processo resta agganciato al vecchio handle ALSA; MIDI e "nota di test OK", ma nessun suono. | L'orchestratore controlla `/proc/asound/cardN/pcm0p/sub0/status` (o eventi udev); se l'uscita configurata è `closed` con FluidSynth vivo, riavvia FluidSynth. All'avvio attende che la scheda sia stabile per qualche secondo. La "nota di test" verifica anche che il PCM sia RUNNING. |
| 6b.2 | FluidSynth di sistema Debian (unità *utente*) attivo in parallelo. | **Fatto** (commit su branch + mascherato sul Pi). |
| 6b.3 | Log di sistema non persistenti: i log del guasto del pannello (404 + SSH muto, 12:50) sono andati persi al riavvio. | `install.sh` crea `/var/log/journal` con un limite di dimensione (es. 100 MB). |
| 6b.4 | Il sistema gira da una chiavetta USB (SanDisk Ultra Fit), filesystem chiuso male al riavvio. | Segnalarlo in Diagnostica (disco, temperatura, errori I/O dal kernel); consigliare un SSD USB. |

## Fase 6c — Nuova funzione: controllo dei picchi audio

Oggi FluidSynth (2.4.4, senza limiter interno) scrive direttamente su `hw:N,0`: nei brani con molte voci la somma satura e "spara".

| # | Intervento | Note |
|---|---|---|
| 6c.1 | **Limiter/compressore ALSA**: `swh-plugins` + PCM `ladspa` in `/etc/asound.conf.d` (limiter lookahead o `sc4`) davanti alla scheda scelta; FluidSynth suona su quel PCM. Nel pannello: Compressione **Spenta (predefinita)** / Minimo / Medio / Massimo. | Misurare la latenza aggiunta e la CPU sul Pi 4 prima di attivarlo di default. Si integra con la scelta dell'uscita (jack/USB/HDMI). |
| 6c.2 | Curva di compressione delle velocity nell'orchestratore (opzionale). | Latenza zero; complementare a 6c.1. |
| 6c.3 | Gain per SoundFont, ricordato a ogni cambio. | Evita gli sbalzi tra un SF2 e l'altro. |


**Preset (valori iniziali, da tarare a orecchio):**

| Preset | SC4 soglia | Rapporto | Attacco / rilascio | Makeup | Limiter |
|---|---|---|---|---|---|
| Spento (predefinito) | — | — | — | — | — (uscita diretta) |
| Minimo | −6 dB | 2:1 | 15 / 250 ms | +2 dB | −1 dB |
| Medio *(provato il 24/12)* | −12 dB | 3:1 | 10 / 200 ms | +4 dB | −1 dB |
| Massimo | −18 dB | 5:1 | 5 / 150 ms | +7 dB | −1 dB |


## Fase 6d — Controlli dell'expander dalle app Tabloza (Companion / onScreen)

**Obiettivo:** nel riquadro MidiExpander delle app che usano l'expander (`MidiExpanderSettingsSection.tsx` della Dashboard e lo schermo serata di Sing) mostrare **stato, volume uscita, volume SoundFont e compressione (Minimo / Medio / Massimo)**.

**Perché si può fare senza toccare i ponti:** Companion (`tools/companion-desktop/src/main/services/midiExpanderBridge.ts:195`) e onScreen (`MidiExpanderBridge.kt`) inoltrano la connessione TCP/TLS così com'è. Il Pi manda già un JSON `info` alla connessione (`midi_ws_server.py:167`); basta aggiungere qualche messaggio sullo stesso WSS.

**Protocollo (proposta, versionato):**

| Direzione | Messaggio | Effetto |
|---|---|---|
| app → Pi | `{"tabloza":{"v":1,"get":"status"}}` | Il Pi risponde con lo stato |
| Pi → app | `{"tabloza":{"v":1,"status":{"online":true,"version":"3.4.0","soundfont":"…","output":"USB KT02H20","volume":85,"sf_gain":0.4,"compression":"medium","midi_activity":true}}}` | Anche spontaneo quando qualcosa cambia (push a tutti i client) |
| app → Pi | `{"tabloza":{"v":1,"set":{"volume":70}}}` | Volume ALSA, immediato |
| app → Pi | `{"tabloza":{"v":1,"set":{"sf_gain":0.5}}}` | Gain FluidSynth via shell, immediato |
| app → Pi | `{"tabloza":{"v":1,"set":{"compression":"off"\|"min"\|"medium"\|"max"}}}` | Preset compressore (6c.1); **predefinito `off`** |

- **Solo impostazioni non distruttive** sul canale WSS (niente rete, SF2, aggiornamenti, password): il resto resta nel pannello con il login.
- **Origin allowlist** sul WSS (1.10): i ponti passano l'header `Origin` della pagina (tabloza.live), quindi il controllo funziona anche attraverso il ponte.
- **Compressione:** **spenta di base** (uscita diretta). Tre PCM ALSA predefiniti (`tabloza_comp_min/medium/max`, SC4 + limiter lookahead). Cambiare preset richiede di riaprire l'uscita di FluidSynth: c'è circa 2–3 s di silenzio, quindi la UI lo dice («si applica tra un brano e l'altro») e il Pi rifiuta il cambio se sta suonando. Valori iniziali dalla prova del 24/12 (medio = soglia −12 dB, 3:1, makeup +4 dB, limiter −1 dB), da tarare a orecchio.
- **Lato Tabloza.live:** client `midiExpanderControl.ts` (WebSocket verso `ws://127.0.0.1:8766`, come `readMidiExpanderInfo`); controlli nel riquadro con componenti del design system (`Slider`, `SegmentedControl`/select per il preset, stato con chip); testi it/en/es; test unitari del protocollo; se l'expander non risponde ai messaggi `tabloza` (versione vecchia), i controlli restano nascosti.
- **Lato MidiExpander:** gestore dei messaggi in `midi_ws_server.py` che riusa le stesse funzioni del pannello (config + segnale all'orchestratore); test unitari.

## Fase 6e — Accesso senza login dalle app Tabloza: abbinamento per dispositivo

**Proposta dell'utente:** una chiave nota a tabloza.live e alle sue app che autorizza l'accesso senza login.

**Problema di una chiave unica condivisa:** il JavaScript del sito è pubblico, quindi chiunque potrebbe estrarla; e sarebbe uguale su tutti i MidiExpander, quindi diventerebbe una password universale impossibile da revocare.

**Soluzione: abbinamento per dispositivo (pairing).**
1. La prima volta, in Companion o onScreen, l'utente preme «Collega MidiExpander» e inserisce **una sola volta** la password del pannello (oppure conferma un codice di 6 cifre mostrato sul display del Pi).
2. Il Pi genera un **token casuale per quell'app** (256 bit), lo salva come hash in `/var/lib/tabloza/paired_apps.json` con nome e data, e lo restituisce.
3. L'app (non la pagina web) conserva il token nel portachiavi del sistema. Il **ponte lo aggiunge da solo** a ogni connessione verso il Pi (header `X-Tabloza-Token`), quindi la pagina dello schermo serata non lo vede mai.
4. Con il token valido il Pi accetta i comandi del canale WSS (Fase 6d) e apre il pannello già autenticato in «Impostazioni» (cookie di sessione emesso dal Pi su `/api/auth/token`).
5. Nel pannello, in Sistema → Sicurezza, l'elenco delle app collegate con il pulsante **Revoca**. Cambiare la password revoca tutto.

**Cosa cambia nei ponti:** Companion (`midiExpanderBridge.ts`) e onScreen (`MidiExpanderBridge.kt`) oggi inoltrano i byte senza leggerli; per aggiungere l'header devono intervenire sulla richiesta di upgrade HTTP iniziale. È una modifica piccola ma tocca entrambe le app.

**Senza token** tutto funziona come oggi: la musica suona (il MIDI non richiede autenticazione), i controlli restano nascosti e «Impostazioni» apre il login.

## Fase 5b — Traduzione spagnola del pannello MidiExpander

- Aggiungere `es` a `i18n.js` (pannello e kiosk) con le stesse chiavi di `it`/`en`, con terminologia allineata a `apps/platform/frontend/src/i18n/locales/es.ts` di Tabloza.live. Selettore lingua IT / EN / ES.
- Lingua predefinita dalla lingua del browser (`navigator.language`), ricordata in `localStorage`.
- Gli errori del backend passano a codici tradotti nel frontend (vedi Fase 5), così sono tradotti anche in spagnolo.
- Test: chiavi presenti in tutte e tre le lingue (fallisce se ne manca una).

## Fase 7 — Verifica delle funzioni esistenti

### 7a. Test automatici da aggiungere

1. **(A)** Test con il client Flask: ogni route `/api/*` richiede l'auth; `/kiosk` da remoto non autentica; validazione degli input.
2. **(A)** Update e install con fetch, apt e pip falliti (comandi finti nel PATH) + `shellcheck` su `scripts/` e `install.sh`.
3. **(A)** Contratto JS↔API: le chiavi di payload e risposte usate da `app.js`/`kiosk.js` esistono in `app.py`.
4. **(M)** Riconnessione a una rete salvata, scrittura concorrente della config, attesa del riavvio del synth.
5. **(M)** Isolare `/run` e `nmcli` nei test e aggiungere `requirements-dev.txt` (flask, bcrypt, pytest). Oggi 3–4 test falliscono sul Mac per motivi d'ambiente.
6. `tools/ux-check.sh` (3.10).

### 7b. Checklist manuale sul Pi (dopo ogni rilascio)

| Area | Prova | Esito atteso |
|---|---|---|
| Accesso | Login, password errata, logout; `/kiosk` da un altro PC | Errore chiaro; il kiosk remoto chiede il login |
| MIDI RTP | Nota da Mac (Audio MIDI Setup) | Suona; LED MIDI attivo; `aconnect -l` corretto |
| MIDI USB | Tastiera USB collegata a caldo | Suona senza riavvio |
| MIDI WSS | Tabloza Sing → `wss://tabloza-me.local:8765` | Suona; latenza stabile |
| SysEx GS/GM | Reset da file `.mid` | Checksum valido; nessun blocco |
| SoundFont | Carica, seleziona, imposta predefinito, elimina; SF2 > 500 MB | Nessun 500; stato coerente dopo il riavvio |
| Synth | Gain, riverbero, chorus, riavvio motore (pannello e kiosk) | Effetto udibile; "pronto" solo a riavvio finito |
| Audio | Test suono su jack, HDMI, USB; volume 0–100 | Uscita giusta; volume applicato |
| Bluetooth | Pairing e uscita su speaker BT | Funziona con l'utente non `pi` |
| Wi-Fi | Scansione, connessione, rete salvata, eliminazione | La password resta; nessun profilo non Wi-Fi eliminabile |
| Hotspot | Spegnere il router → fallback → riaccenderlo | Torna alla rete nota |
| LAN diretto | Cavo diretto al Mac; "Forza LAN diretto" su una rete con router | Avviso; nessun DHCP abusivo |
| Aggiornamento | Online dal pannello; offline (Wi-Fi giù); ZIP | Pannello sempre attivo dopo; nessun `rm -rf` |
| Riavvio | Riavvio software e reboot | Tutti i servizi attivi; nessun timeout allo stop |
| Responsive | 360, 768, 1280, 1920 px; kiosk 800×480 | Nessun overflow; navigazione adatta alla larghezza |

---

## Ordine di lavoro e rilasci proposti

1. **v3.3.1** — Fase 0 + Fase 1 + Fase 2 (sicurezza e funzioni rotte) + test 7a.1–3. Primo aggiornamento via SSH.
2. **v3.4.0** — Fase 3 + Fase 4 (design system, barra, login, responsive) + `ux-check`.
   **Fatto (24/12/2026, branch locale):** `tokens.css` + `fonts.css` comuni a pannello, kiosk e setup-sing;
   sprite `icons.svg` (Phosphor regular, 56 icone) al posto delle emoji anche nel kiosk; login stile Companion
   con spiegazione della password e `sudo tabloza-reset-password`; barra superiore con striscia e chip
   (dispositivo, SF2, versione) e menu account (lingua, guida, esci); barra laterale richiudibile ≥ 1024px,
   barra in basso con «Altro» sotto; 7 pagine (Stato, Audio, Synth, MIDI, SoundFont, Rete, Sistema) con
   indirizzo `#pagina`; interruttori al posto delle caselle; modale di conferma (foglio dal basso su cellulare)
   e avvisi brevi al posto di `confirm`/`alert`; `?v=` inserito dal server; `tools/ux-check.sh` +
   `tests/test_ux.py`. Restano per la v3.4.x: polling (Fase 5), errori del backend a codici, spagnolo (5b).
3. **v3.4.x** — Fase 5 + Fase 6, test 7a.4–5.
4. A ogni rilascio: checklist 7b sul Pi.

## Decisioni prese (24/12/2026)

- **Login**: stile Companion desktop, senza barra; spiega che si tratta della password del MidiExpander e dove si trova quella predefinita (3.4).
- **Navigazione su PC**: barra laterale come il pannello animatore (Fase 4).
- **Login falliti alle 12:48**: erano dell'utente (la password del dispositivo non era chiara). Servono il testo esplicativo e il reset della password da SSH.

- **Kiosk** (1.1): senza password solo sul display collegato al Pi (`127.0.0.1`); da telefono o PC serve il login normale.

## Domande aperte

- Nessuna al momento.

