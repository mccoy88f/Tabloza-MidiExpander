# Protocollo di controllo sul WebSocket MIDI (v1)

Canale: lo stesso WSS del MIDI (`wss://<pi>:8765`, raggiunto dalle pagine attraverso il ponte di
Tabloza Companion / Tabloza onScreen su `ws://127.0.0.1:8766`). Messaggi **testo JSON**, uno per frame.
I messaggi MIDI di JZZ (`{"id":"Tabloza Sing","midi":{…}}`) restano invariati: il Pi distingue i
messaggi di controllo dalla chiave di primo livello `"tabloza"`.

Accesso: Origin ammesse (`*.tabloza.live`, localhost, `.local`, IP privati, nessun Origin). Il canale
espone **solo impostazioni non distruttive** (volume, gain SoundFont, compressione, stato). Niente
rete, SoundFont, aggiornamenti, password: quelli restano nel pannello con il login.

## Capacità annunciata alla connessione

Il Pi manda già `info` appena la connessione si apre. Da v3.3.1+ contiene anche `tabloza`:

```json
{"info": {"inputs": [], "outputs": ["Tabloza Sing"], "latency_ms": 180,
          "tabloza": {"control": 1, "version": "3.3.1"}}}
```

- `info.tabloza.control` assente → expander vecchio: **il sito nasconde i controlli** e non manda
  messaggi `tabloza`.
- `control: 1` → questo protocollo.

## Messaggi app → Pi

| Messaggio | Effetto |
|---|---|
| `{"tabloza":{"v":1,"op":"get"}}` | Il Pi risponde con `status` |
| `{"tabloza":{"v":1,"op":"set","set":{"volume":70}}}` | Volume uscita ALSA 0–100 (immediato) |
| `{"tabloza":{"v":1,"op":"set","set":{"sf_gain":0.5}}}` | Gain FluidSynth (immediato), limitato a `sf_gain_min`…`sf_gain_max` |
| `{"tabloza":{"v":1,"op":"set","set":{"compression":"min"}}}` | `"off"` \| `"min"` \| `"medium"` \| `"max"` |

Un `set` può contenere più chiavi. Campo opzionale `"req"` (stringa ≤ 32 caratteri): viene
ripetuto nella risposta per abbinarla alla richiesta.

## Messaggi Pi → app

**Stato** (risposta a `get` e a ogni `set` riuscito; dopo un `set` viene inviato anche a tutti gli
altri client collegati):

```json
{"tabloza": {"v": 1, "op": "status", "req": "a1", "status": {
  "version": "3.3.1",
  "engine_running": true,
  "soundfont": "Yamaha tyros 4 just t4.sf2",
  "soundfont_loading": false,
  "output": "plughw:1,0",
  "volume": 85,
  "sf_gain": 0.4, "sf_gain_min": 0.0, "sf_gain_max": 4.0,
  "compression": "min",
  "compression_available": true,
  "midi_active": true
}}}
```

- `midi_active`: MIDI ricevuto negli ultimi 3 s (sta suonando).
- `compression_available`: `false` se sul Pi mancano i plugin LADSPA → il sito disabilita la scelta.

**Errore**:

```json
{"tabloza": {"v": 1, "op": "error", "req": "a1", "code": "busy_playing", "error": "testo in italiano"}}
```

| `code` | Quando | Cosa fa il sito |
|---|---|---|
| `bad_request` | JSON/valori non validi, chiave sconosciuta | Mostra errore generico |
| `busy_playing` | Cambio compressione mentre il MIDI è attivo | «Si applica tra un brano e l'altro» |
| `unavailable` | Compressione senza plugin, orchestratore spento | Disabilita il controllo |
| `internal` | Errore imprevisto | Errore generico |

## Note di comportamento

- **Volume e gain** si applicano subito: il sito invia al rilascio dello slider (o con debounce
  ~150 ms durante il trascinamento).
- **Compressione**: richiede di riaprire l'uscita audio di FluidSynth → circa 2–3 s di silenzio.
  Il Pi rifiuta il cambio (`busy_playing`) se il MIDI è attivo. **Predefinito: `off`.**
- Preset (SC4 + limiter lookahead a −1 dB):

  | Preset | Soglia | Rapporto | Attacco/rilascio | Makeup |
  |---|---|---|---|---|
  | `min` | −6 dB | 2:1 | 15/250 ms | +2 dB |
  | `medium` | −12 dB | 3:1 | 10/200 ms | +4 dB |
  | `max` | −18 dB | 5:1 | 5/150 ms | +7 dB |

- Il canale non è autenticato oltre all'Origin: con l'abbinamento per dispositivo (piano, Fase 6e)
  il ponte aggiungerà un token e il Pi potrà richiederlo per i `set`.
