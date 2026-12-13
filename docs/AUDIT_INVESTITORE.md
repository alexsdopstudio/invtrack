# Audit di InvTrack visto da un investitore — 13 dicembre 2026

Fatto sul codice di `main` (commit `a219d14`) e sui **dati veri** scaricati nel cloud: 200 titoli, 5 anni di prezzi, insider, Senato, 8-K, FRED, contratti e 13F (`data/`).
Ogni affermazione indica come l'ho verificata. Dove non sono certo, lo scrivo.

---

## Verdetto in breve

1. **Il sistema non ha ancora dimostrato di saper scegliere titoli che battono il mercato.**
   - Lo **score** non è mai stato validato: non c'è storico.
   - Lo **swing** è stato validato e **perde**: −0,11R a trade su 1.240 trade in 5 anni.
2. **Il "multi-fonte" è quasi solo un'etichetta.**
   - Nel backtest, il settore era una conferma nel 100% dei trade; le altre fonti hanno votato in 5 su 1.240.
   - Nello score, il 90% dei titoli è valutato solo su fondamentali e momentum.
3. **I pesi sono al contrario rispetto alle evidenze.**
   - Il segnale con le prove più deboli, il Congresso, pesa il 30%.
   - Quello con le prove più solide, il momentum, pesa il 15%.
4. **Ci sono 4 bug che falsano i numeri che leggi:**
   - esiti delle idee dopo split e dividendi;
   - un "rendimento 1 anno" che in realtà è a 5 anni;
   - risk flag che contano le vendite programmate;
   - un 60% di titoli "bullish" che rende la soglia inutile.
5. **Oggi lo strumento propone 6 short in regime difensivo:** è esattamente la configurazione che il backtest dice che perde di più.

Un investitore esperto oggi non metterebbe soldi su questi output. Si può costruire qualcosa che valga, ma prima va dimostrato e poi automatizzato, non il contrario.

---

## A. Cosa dicono i dati veri (verificato sul database)

| Fatto | Numero | Perché conta |
|---|---|---|
| Titoli con score | 208 | — |
| …valutati **solo** su fondamentali + momentum | **187 (90%)** | Lo score "composito" in pratica è 70% fondamentali + 30% momentum |
| …con tutte e 4 le componenti | 5 | — |
| Mediana dello score | **60,03** | Metà del mercato risulta "bullish" (≥60): la soglia non discrimina |
| Titoli ≤40 (bearish) | 7 su 208 | Lo score quasi non sa dire "no" |
| Top 10 dello score | **tutti** solo fondamentali + momentum (REGN, HDB, IBN, DIS, ICE…) | Chi ha meno dati sale in classifica (vedi B1) |
| Trade del backtest swing con il settore come conferma | **1.240 su 1.240** | Altre fonti a favore: Congresso 2 volte, 8-K 3; insider, fondamentali e contratti mai |
| Idee swing di oggi | 6, tutte **short**, in regime difensivo | Nel backtest gli short perdono −0,37R a trade |
| Titoli con insider che hanno il flag "Insider selling cluster (serious)" | 4 su 5 | CSCO: 52 vendite, **tutte** programmate 10b5-1 (vedi C3) |

---

## B. Errori di impostazione (logica da investitore)

### B1. I titoli con meno dati vincono la classifica — `scoring/engine.py`
Quando una componente manca, il suo peso viene ridistribuito sulle altre. Il principio "mai uno zero silenzioso" è giusto, ma ha un effetto collaterale:
- **Senza dati insider:** un titolo non può essere penalizzato dalle vendite degli insider.
- **Con dati insider:** un titolo coperto ha quasi sempre insider che vendono, perché i manager vendono di routine.
- **Risultato:** la classifica premia l'**assenza di informazione**.

Rientrano qui gli ADR stranieri (HDB, IBN, PDD, SNY): sono esenti dal Form 4, quindi non avranno mai dati insider.

Lo stesso succede con il "neutro". CSCO ha 31 vendite, tutte 10b5-1:
- quelle vendite sono escluse dal calcolo, eppure l'insider conta come dato presente a 50 e pesa il 20%;
- un titolo senza alcuna operazione insider, invece, ridistribuisce quel peso.

Due titoli con la stessa informazione utile ottengono score diversi.

**Correzione:** confrontare solo titoli con la stessa copertura, oppure trattare "nessun segnale informativo" come mancante. In classifica va mostrata la copertura (es. "2/4 fonti").

### B2. Pesi al contrario rispetto alle evidenze — `scoring.yaml: weights`
| Componente | Peso | Cosa dice la ricerca |
|---|---|---|
| Congresso | **30%** | Dopo lo STOCK Act i portafogli dei parlamentari, in media, non battono il mercato (Belmont et al., *J. Public Economics* 2022; Eggers & Hainmueller 2013). Inoltre i dati arrivano fino a 45 giorni dopo, oggi solo dal Senato, e ogni operazione è una fascia di importo ($1k–15k). |
| Fondamentali | 35% | Utili, ma solo se misurano qualità e valore in modo corretto (vedi B3) |
| Insider | 20% | Gli **acquisti** di dirigenti sono uno dei segnali gratuiti più solidi (Lakonishok & Lee 2001; Cohen-Malloy-Pomorski 2012). Le vendite quasi non predicono nulla. |
| Momentum | **15%** | Il fattore con più evidenze nel lungo periodo (Jegadeesh & Titman 1993) |

Sui dati veri, il Congresso dà quasi sempre ~50. CSCO ha 1 acquisto da ~$8k e il Congresso vale 50,47, con il 30% del peso: comprime lo score verso 50 senza aggiungere informazione.

**Correzione:** il Congresso diventa contesto o un segnale di scoperta, non il 30% dello score. Più peso al momentum e agli acquisti insider. Da validare col backtest (vedi D).

### B3. I fondamentali misurano la cosa sbagliata — `scoring/fundamentals.py`, `scoring.yaml: fundamentals`
- **Stesse soglie per tutti i settori.**
  - Banche (WFC, USB): il margine operativo è "excellent" e il P/E 10 è "excellent". Per una banca contano ROE, ROTE e qualità del credito.
  - REIT (O, SPG, AMT): il P/E e il debito/patrimonio non hanno senso; si usa P/FFO. SPG ha un P/E di 16 ("good") ma un P/E forward di 32,7: l'utile trailing contiene una componente una tantum.
- **Mancano le metriche che fanno guadagnare:** free cash flow e FCF yield, ROIC/ROE, profittabilità lorda (Novy-Marx 2013), diluizione azionaria, copertura degli interessi e **revisioni delle stime degli analisti**. yfinance le fornisce gratis, ma `_RAW_KEYS` (`ingestion/fundamentals.py:18`) le scarta: nel database `freeCashflow` e `returnOnEquity` sono vuoti per tutti.
- **Valori a gradini:** un P/E di 14,9 vale 90, uno di 15,1 vale 70.
- **Valutazione senza contesto:** il P/E trailing di un ciclico a fine ciclo sembra "excellent" proprio quando gli utili stanno per crollare (value trap).
- **Non verificabile sul passato:** di yfinance si ha solo l'istantanea di oggi. Nel backtest la copertura dei fondamentali è 0% in tutti gli anni, quindi il loro voto nello swing non è mai stato testato.

### B4. Il momentum è misurato in modo che la ricerca sconsiglia — `scoring/momentum.py`
- **Finestra sbagliata:** la forza relativa usa gli ultimi 90 giorni, ultimo mese incluso. Il momentum documentato è 12 mesi meno l'ultimo, perché l'ultimo mese tende a invertire.
- **Saturazione:** la funzione tanh con scala del 10% satura presto. RCL vale 93,6, quindi chi è salito molto viene premiato al massimo proprio quando il rischio di inversione è più alto.

### B5. Insider: la scala non tiene conto della dimensione dell'azienda — `scoring/insider.py`
- **Soglia fissa:** `dollar_scale` è $1M per tutti.
  - NVDA, $3 trilioni di capitalizzazione: 2 vendite discrezionali portano lo score insider a **0**, il minimo possibile.
  - Una small cap: un acquisto da $1M satura il segnale.
- **Stesso difetto nello swing:** le soglie (`insider_min_buy_value` $25k, `insider_min_sell_value` $250k) sono assolute. Vanno rapportate alla capitalizzazione o alla retribuzione.
- **Vendite:** vanno ignorate quasi del tutto. Conta l'acquisto con soldi propri, soprattutto se il primo dopo anni ("opportunistic", non "routine").

### B6. Lo swing è "trend + settore", e perde — `swing/setups.py`, risultati del backtest #2
- **Il settore non conferma niente:** il trend del titolo fa da filtro, e il settore (il terzo più forte di 11 ETF) è sempre attivo per circa 4 settori. Il settore è in gran parte la stessa informazione del titolo che batte il mercato, quindi non è una conferma indipendente.
- **Nessun punto d'ingresso:** l'idea si compra all'apertura successiva qualunque cosa sia successo, senza attendere un pullback o una rottura. Comprare dopo il rialzo con stop a 2 ATR e target a 4 ATR, su titoli già in trend, dà il 33% di trade vincenti e un'expectancy negativa.
- **Short e regime neutro distruggono valore:**
  - short −0,37R, regime neutro −0,22R, regime difensivo −0,37R;
  - eppure `regime_policy` tiene gli short al 50% in regime neutro e al 100% in regime difensivo.
  - Oggi le idee proposte sono 6 short.
- **Selezione a parità di voti:** quasi tutti i candidati hanno lo stesso `net_support` (1). Quando il portafoglio è pieno (30.344 rifiuti nel backtest), si prende chi viene prima **nell'ordine della lista**, cioè le società più grandi, non i setup migliori.
- **Regime con voti doppi:** 3 dei 7 segnali sono varianti dello stesso trend di SPY (prezzo contro la media a 200 giorni, contro quella a 50, incrocio 50/200). Sono "7 voti" ma in realtà circa 4 informazioni indipendenti.
- **Costi degli short non modellati:** prestito titoli (alto sugli ADR e sui titoli molto shortati) e dividendi pagati.

### B7. Lo screener è vuoto per costruzione — `screener.py:117`
- **Universo sbagliato:** lo screener cerca small cap di crescita ($50M–$2B), ma gira solo sui titoli target (oggi AAPL, MSFT, NVDA, WFC, CSCO, O), tutti mega cap. Il criterio di capitalizzazione fallisce sempre: **non può mai trovare un titolo**.
- **Liquidità incoerente:** ADV minimo di 150k azioni nello screener contro $5M di controvalore nello swing.

### B8. La scoperta di titoli nuovi è quasi nulla — `ingestion/targets.py`
- **Universo:** watchlist più i primi 25 acquistati dal Congresso. Con 99 operazioni (solo Senato, 90 giorni) aggiunge 3 titoli: WFC, CSCO, O.
- **Scan insider:** la scansione insider su tutto il mercato è lo strumento giusto per trovare titoli, ma è **spenta di default** nei run (`INSIDER_SCAN_ENABLED=false`).

---

## C. Bug che falsano i numeri

> ✅ = corretto (commit successivo all'audit), con test dedicati.

### ✅ C1. Esiti delle idee sbagliati dopo split e dividendi — `swing/ideas.py:173` (`update_outcomes`)
- **Il meccanismo:** le idee aperte vengono rivalutate da capo ogni giorno, su prezzi **aggiustati** che il fornitore riscrive dopo ogni dividendo o split, mentre ingresso, stop e target restano salvati nella scala vecchia.
- **Effetto, verificato con una simulazione sul codice vero (`grade`):**
  - Split 2:1 durante l'idea → l'idea diventa `skipped` e **sparisce dalle statistiche**.
  - Dividendo dell'1% → R da **1,00 a 1,32** (+32%), perché lo stop resta fermo mentre il fill si sposta.
- **Cosa non tocca:** il backtest, perché usa una serie sola e coerente.
- **Correzione:** salvare il fattore di aggiustamento all'ingresso, oppure valutare l'idea su prezzi non aggiustati.

### ✅ C2. Il "rendimento 1 anno" del calcolatore è a 5 anni — `queries.py:283`, `ReturnsCalculator.tsx:30`
- **Il bug:** `cagr_1y` è calcolato su **tutto** lo storico salvato. Da quando lo storico è passato a 5 anni (`prices.history_years`) è un CAGR a 5 anni, mostrato come "past year's trend". Lo stesso vale per il max drawdown.
- **Il difetto di fondo:** lo scenario base estrapola il rendimento passato ("repeated"). Per un investitore è un errore classico: chi è salito di più mostra la proiezione più ricca.

### ✅ C3. Il risk flag "Insider selling cluster (serious)" conta le vendite programmate — `risk.py:36-39`
Lo score esclude le vendite 10b5-1, il flag no, e non ha soglie di importo. CSCO ha 52 vendite, tutte programmate, e riceve comunque il flag "serio". In pratica quasi ogni mega cap è sempre "serious", e gli alert diventano rumore: oggi 4 dei 15 alert sono questi risk flag.

### ✅ C4. Gli alert sulla soglia 60 scattano a ripetizione — `alerts.py:114-118`
Gli alert scattano quando lo score attraversa 60 o 40, senza margine di tolleranza: 59,9 → 60,1 → 59,8 → 60,2 genera un alert al giorno. La mediana dei titoli è proprio **60,03**.

### ✅ C5. (Minore) La copertura dei contratti nel backtest è falsa — `swing/setups.py` (`Context.since`)
- **Causa:** "dati disponibili da" usa la prima data di inizio dei contratti (2020), ma i contratti vengono scaricati solo per le assegnazioni dell'ultimo anno. Così 2022–2025 risultano "coperti, nessun contratto" invece che "mancanti".
- **Effetto:** la tabella di copertura mostra 1,0 per i contratti in tutti gli anni. Non cambia i trade (un voto neutro non conta), ma il report mente.

---

## D. Cosa serve per fare soldi davvero (in ordine)

1. **Prima la prova, poi l'automazione.** Il backtest c'è ed è onesto (fill all'apertura successiva, costi, limiti di portafoglio). Va esteso **allo score**: momentum e insider si possono ricostruire sul passato, i fondamentali solo dagli XBRL SEC (vedi punto 4). Se un segnale non batte SPY su 5 anni, fuori o a peso zero.
2. **Togliere ciò che perde, come regola predefinita:** niente short, solo long in regime favorevole. Su 2025–26, anni non usati per sceglierla, questa variante ha fatto +0,25R a trade, ma su soli 179 trade e su un universo che favorisce i long. Serve un universo senza survivorship bias prima di fidarsi.
3. **Pesi coerenti con le evidenze:** Congresso a contesto, più peso a momentum 12-1 e acquisti insider (rapportati alla capitalizzazione, con priorità ai dirigenti e ai primi acquisti dopo anni), soglie per settore.
4. **Fondamentali storici gratuiti:** EDGAR XBRL (`companyfacts` su data.sec.gov, già nell'ambiente) dà ricavi, utili, FCF e debito trimestre per trimestre **con data di deposito**. È l'unico modo per avere fondamentali point-in-time e testarli.
5. **Metriche di qualità e valore che contano:** FCF yield, ROIC, profittabilità lorda, diluizione, revisioni delle stime degli analisti. Sono gratuite da yfinance o XBRL; oggi vengono buttate.
6. **Un universo vero e stabile:** S&P 500 + 400 + 600 con la composizione storica (lista dei membri per data). Oggi uno screener small cap gira su 6 mega cap.
7. **Classifica onesta:** mostrare la copertura delle fonti, confrontare solo titoli con la stessa copertura, mostrare il percentile invece di soglie fisse 60/40 che metà del mercato supera.
8. **Ingresso e uscita swing:** pullback verso la media a 20 giorni o rottura con volume, invece di "compra all'apertura"; ordinare i candidati per forza del setup e non per ordine di lista.
9. **Portafoglio reale:** le tue posizioni, la concentrazione, la correlazione e la dimensione rispetto al tuo patrimonio vero (`account_size` è ancora 10.000 di default).

---

## E. Cosa ho verificato e cosa no

- ✅ **Verificati sul database reale:** tutti i numeri della sezione A, i dati di yfinance mancanti, la copertura e le categorie del backtest, i risk flag, le date dei contratti.
- ✅ **C1 verificato** con una simulazione che chiama `ideas.grade` (split e dividendo).
- ✅ **C2–C5 verificati** leggendo il codice indicato.
- ⚠️ **I riferimenti accademici** (sezione B2) sono da letteratura nota e li cito a memoria. Le conclusioni generali sono consolidate, i dettagli dei singoli studi vanno controllati se ti servono.
- ⚠️ **NVDA:** nella serie dei prezzi ci sono movimenti giornalieri di −14% e +31% a novembre 2026. Non ho verificato se siano reali o un errore del fornitore. La pagina Data health dovrebbe segnalarli.
- ❌ **Non verificabile oggi:** se lo score predice qualcosa. Non c'è storico (vedi D1).

---

## F. Validazione dello score (dopo l'audit)

Comando: `python -m app.cli validate-score --years 4 --horizon 21` (modulo `app/validation.py`).
- **Universo:** i 200 titoli di `data/universe_top200.txt`.
- **Metodo:** ogni 21 sedute (47 date, senza sovrapposizioni) ogni fattore è calcolato **solo con i dati disponibili quel giorno** e confrontato con il rendimento dei 21 giorni successivi rispetto a SPY.
- **Statistiche:** IC = correlazione di rango tra fattore e rendimento futuro; con |t| < 2 il risultato non si distingue dal caso.

| Fattore | IC medio (t) | Q5 − Q1 al mese (t) | Lettura |
|---|---|---|---|
| Componente momentum dello score | −0,014 (−0,5) | +0,06% (0,06) | **Nessun potere predittivo** |
| Momentum 12-1 (letteratura) | +0,017 (+0,5) | +0,47% (0,5) | Segno giusto, ma **non significativo** |
| Prezzo vs media a 200 giorni | −0,006 (−0,2) | +0,06% (0,07) | Nessun potere predittivo |

**Fasce dello score momentum**, rendimento medio a 1 mese contro SPY:
- **≥60 ("bullish"):** +0,70%
- **40–60:** +0,36%
- **≤40 ("bearish"):** **+1,08%**

L'etichetta "bullish" non ha selezionato titoli migliori; i "bearish" hanno fatto meglio. Sull'orizzonte a 63 sedute (16 date) il quadro è lo stesso: nessun fattore ha |t| > 1.

**Come leggerlo, onestamente:**
- **I quintili sono a U:** entrambi gli estremi battono SPY. Il rendimento non è corretto per il rischio, quindi i titoli più volatili (agli estremi di qualunque classifica di trend) salgono di più in un mercato rialzista. Questo è beta, non abilità di scelta.
- **L'universo penalizza il momentum.** Sono le 200 più grandi *di oggi*: vi rientrano i titoli che erano crollati e poi si sono ripresi (bias di sopravvivenza), cioè proprio i "perdenti" che il momentum scarta. Serve la composizione storica dell'indice.
- **Pochi dati:** 47 date sono poche per vedere un effetto reale ma piccolo (IC 0,03–0,05), che richiederebbe circa 60–100 date. Il test **non dimostra che il momentum sia inutile**: dimostra che **in questo universo e in questo periodo non c'è evidenza** che lo score aggiunga valore.
- **Componenti non testabili:** insider, Congresso e fondamentali non hanno storico point-in-time (vedi `untestable` nell'output). Il loro peso nello score (85%) non è supportato da alcuna verifica.

**Conseguenza pratica:** oggi nessuna parte dello score ha un'evidenza che giustifichi di comprare un titolo perché "ha 70". Il passo successivo è dare a questo test dati migliori:
- fondamentali storici dagli XBRL della SEC;
- uno storico insider più lungo (lo scan del mercato con backfill);
- un universo senza survivorship bias;

e misurare tutto con rendimenti corretti per il beta.

### F2. Fondamentali point-in-time dagli XBRL SEC

Ora i fondamentali si possono testare. Fonte: `ingest xbrl` (companyfacts SEC, ogni valore con la data di deposito), calcolo in `app/fundamentals_pit.py`. Ogni metrica è ricostruita **solo con i bilanci depositati prima di quella data**; le rettifiche successive non sono visibili in anticipo.
- **Copertura:** 185 dei 200 titoli hanno bilanci XBRL (gli altri sono esteri senza dati SEC). Al 3 giugno 2024: crescita ricavi per 148 titoli, P/E per 119, margine operativo per 114 (le banche non lo riportano).
- **Controlli a campione** contro i valori noti: AAPL (crescita FY22 +7,8%, P/E ~25), GOOGL, META (cap. ~$335B e P/E ~12 a gennaio 2023), NVDA, MSFT, KO coincidono.

Risultati sui 200 titoli, 2022–2026 (rendimento in eccesso su SPY):

| Fattore | 21 sedute: IC (t) / Q5−Q1 (t) | 63 sedute: IC (t) / Q5−Q1 (t) |
|---|---|---|
| **Score fondamentali** (regole live) | +0,011 (0,7) / +0,07% (0,2) | +0,039 (1,5) / +1,5% (1,1) |
| Crescita ricavi YoY | +0,040 (1,5) / +1,6% (1,7) | **+0,101 (2,2) / +7,8% (2,3)** |
| Margine operativo | −0,031 (−1,8) / −1,7% (−2,3) | −0,047 (−1,6) / −6,1% (−2,2) |
| Earnings yield (inverso del P/E) | −0,005 (−0,2) / −1,4% (−1,5) | −0,036 (−0,8) / −5,5% (−1,9) |
| FCF yield | 0,000 (0,0) / −1,0% (−1,2) | −0,034 (−0,6) / −4,8% (−1,6) |
| Gross profitability | −0,022 (−1,0) / −1,5% (−1,9) | −0,052 (−1,5) / −5,1% (−1,6) |
| Book/market | +0,014 (0,6) / 0,0% (0,0) | +0,009 (0,3) / −1,3% (−0,9) |
| Debito/patrimonio basso | +0,007 (0,3) / +0,7% (1,0) | +0,038 (1,0) / +3,8% (1,8) |

Fasce dello score fondamentali a 63 sedute: ≥60 **+2,6%**, 40–60 +2,2%, ≤40 +1,6% contro SPY (a 21 sedute nessun ordine).

**Lettura onesta:**
- **Lo score fondamentali (35% del peso) non ha evidenza significativa.** Il segno è giusto a 63 sedute e le fasce sono nell'ordine atteso, ma t 1,5 non basta.
- **La crescita dei ricavi è l'unico fattore oltre t 2**, ma va presa con cautela:
  - ho testato 11 fattori su 2 orizzonti: per puro caso ci si aspetta circa un risultato con t > 2;
  - l'universo è quello di oggi, e i titoli che *oggi* sono tra i 200 più grandi sono proprio quelli che sono cresciuti. È il fattore più gonfiato dal survivorship bias;
  - 15 date a 63 sedute sono poche.
- **Valore e qualità (P/E basso, FCF, margini) hanno segno negativo** in questo periodo: hanno vinto i titoli con margini e rendimenti bassi. È coerente con un mercato 2023–26 guidato dalla crescita e dall'AI, e di nuovo con il survivorship bias (i "brutti" ancora nella lista di oggi sono quelli che si sono ripresi). Non è una prova che il valore non funzioni.
- **Limiti residui:** rapporti non neutrali per settore (banche e REIT confrontati con le industriali, come nello score live); rendimenti non corretti per il beta; le società che hanno cambiato CIK (es. XOM nel 2025) hanno pochi anni di storico.

**Conseguenza pratica:** con i dati gratuiti disponibili, nessuna componente dello score ha ancora un'evidenza solida. Il candidato più promettente è la crescita dei ricavi, che merita più peso solo se regge su un universo senza survivorship bias.
