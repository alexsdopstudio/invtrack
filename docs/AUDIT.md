# Audit InvTrack — dicembre 2026

Revisione del codice su `main` (commit `40e59cb`). Ogni punto indica il file e cosa succede in concreto. Priorità: **P0** = numeri sbagliati o fuorvianti, **P1** = spreco di risorse o dati persi, **P2** = miglioramento.

## P0 — Errori che falsano i numeri

### ✅ 1. Gli esiti swing sono calcolati su un prezzo d'ingresso che non puoi ottenere
`swing/ideas.py:grade` misura l'R partendo dalla **chiusura** del giorno dell'idea. Però il brief arriva dopo la chiusura e il piano stesso dice "il fill reale avviene all'apertura successiva". Il gap notturno non è contato: le idee che vanno in trend tendono ad aprire nella loro direzione, quindi la revisione in R è **sistematicamente ottimista**.
**Correzione:** ingresso = apertura della seduta successiva, rischio ricalcolato rispetto a quel prezzo (stop e target restano fissi). Aggiungere slippage e commissioni configurabili.

### ✅ 2. Il Track record conta lo stesso segnale decine di volte
`trackrecord.forward_returns` prende **un campione per ticker per giorno**. Il punteggio di NVDA di lunedì e quello di martedì sono quasi identici e i loro rendimenti a 90 giorni si sovrappongono per 89 giorni su 90. Con 10 ticker per 60 giorni il sistema dichiara 600 campioni, ma l'evidenza indipendente è di circa 10–20. `min_samples: 8` viene quindi superato quasi subito: la pagina dice "dati sufficienti" quando non lo sono, e hit rate e medie sembrano molto più affidabili di quanto siano.
**Correzione:** campioni non sovrapposti (un campione per ticker ogni N giorni = orizzonte), n effettivo mostrato in pagina, intervallo di confidenza sulla media.

### ✅ 3. Le Form 4/A (rettifiche) vengono contate due volte
`ingestion/insider.py` scarica sia le Form 4 sia le 4/A, con chiave `(accession, riga)`. Una 4/A ha un numero di accession nuovo e di solito ripete l'intera transazione, quindi lo **stesso acquisto entra due volte** nel punteggio insider, nei cluster e nella scoperta.
**Correzione:** quando arriva una 4/A, sostituire le righe della Form 4 originale (stesso dichiarante, stessa data, stesso codice) invece di aggiungerle.

### ✅ 4. Leva negativa = voto "eccellente"
`scoring/fundamentals.py:band_metric`: per debito/patrimonio, "più basso è meglio". Un'azienda con **patrimonio netto negativo** ha un rapporto negativo, quindi finisce in fascia "excellent" (90 punti). È il caso opposto: è un segnale di fragilità.
**Correzione:** valori negativi di D/E = "poor" (o metrica esclusa con nota).

### ✅ 5. Le aziende in perdita non vengono penalizzate sulla valutazione
yfinance non fornisce `trailingPE` quando gli utili sono negativi. Il P/E risulta "mancante" e viene saltato, quindi un'azienda in perdita ha una metrica in meno invece di un voto basso. Il punteggio fondamentali di una società in perdita è calcolato solo sulle metriche rimaste.
**Correzione:** EPS negativo (deducibile da margine operativo o `trailingEps`) = P/E "poor", dichiarato nella scheda.

### ✅ 6. "Supporto netto 2" in realtà significa "1 conferma"
`swing/setups.py:evaluate`: il lato (long/short) è scelto dal segnale tecnico, che poi viene contato anche come voto "pro". Il tecnico è quindi **sempre** a favore e `min_net_support: 2` richiede solo una categoria indipendente in più. In più il voto settore usa anch'esso la forza relativa, cioè la stessa informazione del tecnico.
**Correzione:** escludere il tecnico dal conteggio (è il filtro, non un voto) e rivedere la soglia.

### ✅ 7. Voti swing insider e Congresso senza soglia minima
- **Insider** (`_insider`): un solo acquisto da 500 $ di un consigliere, senza vendite, vale un voto rialzista pieno.
- **Congresso** (`_congress`): un singolo trade da 1.000–15.000 $ decide la direzione. Non usa decadimento né i pesi per politico che lo score principale invece applica.

Le due logiche danno risposte diverse sulla stessa cosa.
**Correzione:** soglie minime in `scoring.yaml` e riuso dei sotto-punteggi dello score (insider/congress ≥60 / ≤40), come già fatto per i fondamentali.

## P1 — Inefficienze e dati persi

### ✅ 8. L'ingestione insider riscarica tutto ogni giorno
`insider.ingest` scarica di nuovo l'XML di **ogni** Form 4 degli ultimi 180 giorni, anche se è già nel database. Con 50 ticker sono circa 2.000 richieste al giorno (circa 17 minuti con il limite SEC di 2 richieste al secondo), quasi tutte inutili.
**Correzione:** saltare le accession già presenti prima di fare la richiesta.

### ✅ 9. Ogni salvataggio legge l'intera tabella insider
`upsert_insider_trades` carica **tutte** le righe di `fact_insider_trade`, JSON `raw` compreso, per ogni singolo filing. Con la scansione market-wide la tabella cresce ogni giorno e il costo diventa quadratico: si rallenta da solo nel tempo.
**Correzione:** controllo dei duplicati con una query sulle sole accession del filing corrente.

### ✅ 10. Tetto di 40 Form 4 per azienda
`MAX_FILINGS_PER_CIK = 40`: per le mega-cap (Apple, Alphabet), 40 filing coprono poche settimane di assegnazioni e vendite. La finestra di 90 giorni dello score può essere **incompleta senza che nulla lo segnali**.
**Correzione:** con il punto 8 risolto il tetto può salire molto (si scaricano solo i nuovi), oppure va dichiarata la copertura effettiva.

### ✅ 11. La data di deposito della Form 4 non viene salvata
`FactInsiderTrade` non ha `filing_date`. Lo swing presume che la Form 4 sia pubblica 2 giorni dopo la transazione; le Form 4 depositate in ritardo violano questa ipotesi e lo score usa la data della transazione. Il dato è già nel feed: va salvato e usato come data "point-in-time".

### ✅ 12. I pesi dei politici vengono ricalcolati per ogni ticker
`scoring/congress.compute` chiama `member_weights`, che ricarica tutti i trade del Congresso e tutti i prezzi, **una volta per ogni ticker**. Con un file universo da 500 ticker sono 500 ricalcoli identici.
**Correzione:** calcolare i pesi una volta per esecuzione e passarli al calcolo.

### ✅ 13. Una seconda esecuzione nello stesso giorno può risultare "fallita"
`fundamentals.ingest`: un aggiornamento restituisce 0 righe. Se lo rilanci in giornata e anche un solo ticker dà errore, la condizione `count == 0` fa marcare **tutta l'esecuzione come fallita**, anche se 49 ticker su 50 sono andati bene.

### ✅ 14. Lo scheduler gira anche nel weekend
Scansione completa (inclusi ~30 minuti di insider market-wide) il sabato e la domenica, quando non ci sono prezzi nuovi. Limitarlo a martedì–sabato all'ora scelta (dopo la chiusura USA del giorno prima).

### ✅ 15. La scoperta via Congresso include i venditori
`targets.discovered_tickers` ordina per acquisti netti ma non richiede che siano positivi: se i ticker sono pochi, finiscono nel radar anche ticker venduti in netto.

## Problemi di fondo (strategia)

### A. Il 30% dello score si basa su una fonte che oggi non funziona
Senato in 403 e House senza fonte: dal vivo il componente Congresso è quasi sempre "mancante" e il peso viene ridistribuito. Lo score reale è oggi **fondamentali + insider + momentum**. Va detto chiaramente nella UI, oppure va trovata una fonte (es. Quiver/Capitol Trades hanno dataset pubblici; da valutare termini e accesso).

### ✅ B. Nessuna prova storica: si aspettano 90 giorni per sapere se funziona
Lo strumento più utile c'è già e non è usato: `cli swing-replay` ripercorre le regole swing giorno per giorno sui dati reali. Due limiti lo rendono debole:
1. **Storico prezzi di 1 anno.** Con la media a 200 giorni servono 10 mesi solo per partire. Con 5 anni di storico (yfinance lo dà gratis) il replay diventa un vero backtest.
2. **Universo di oggi.** Il replay usa i ticker che segui adesso, quindi i vincitori di oggi (bias di sopravvivenza). Un universo fisso (es. S&P 500 tramite `UNIVERSE_FILE`) riduce il problema.

Con 1 e 2 risolti e il punto P0-1 corretto, avresti in un giorno un'evidenza su centinaia di trade invece di aspettare mesi.

### C. Lo score composito non è mai stato validato e i pesi sono arbitrari
35/30/20/15 e le soglie dei fondamentali (P/E 15/25/40 uguale per software e banche) sono scelte a priori. I punti 2 e B sono il prerequisito per tararli su dati veri. Le soglie per settore sono il passo successivo.

### ✅ D. Mancano costi e realismo nel sizing
Niente commissioni, slippage o costo di prestito per gli short, niente limite all'esposizione totale (10 idee aperte = 10% del conto a rischio contemporaneamente, spesso nello stesso settore).
**Proposta:** rischio massimo aperto totale e per settore in `scoring.yaml`; le idee oltre il limite diventano "portfolio_full".

## Trovato durante le correzioni

### ✅ E. Prezzi aggiustati mescolati dopo uno split o un dividendo
`ingestion/prices.py` saltava le date già salvate. yfinance però riscrive all'indietro i prezzi aggiustati, quindi dopo uno split lo storico diventava misto (vecchia scala + nuova scala). Risultato: falso "salto da split" e titolo bloccato dallo swing. Ora le chiusure recenti vengono confrontate con quelle salvate e, se non coincidono, lo storico viene riscritto per intero.

### ✅ F. "Nessun dato" scambiato per "segnale neutro" nel passato
Prima del primo record di una fonte, insider, Congresso, 8-K e contratti votavano "neutro" invece di risultare mancanti.

## Ordine consigliato

1. **P0-1, P0-2, P0-6** — rendono onesti i numeri su cui decidi.
2. **P1-8, P1-9, P1-11, P0-3** — ingestione insider corretta e veloce (tutti nello stesso modulo).
3. **P0-4, P0-5, P0-7** — logica dei segnali.
4. **B** — storico 5 anni + replay su universo fisso + rapporto di backtest.
5. **D** — limiti di portafoglio e costi.
6. P1-12…15 — pulizia.
