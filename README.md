# Control Acces Depozite

Aplicație desktop care controlează porțile depozitelor și ale magazinelor pe baza numărului de înmatriculare citit din poză și urmărește cursele camioanelor față de ora estimată de sosire (ETA).

Camionul pleacă dintr-un depozit, trece prin magazine în ordinea din Excel, iar la fiecare poartă aplicația:
1. citește numărul din poză (OCR);
2. decide dacă vehiculul poate trece: **PERMIS**, **OPERATOR** (decide un om) sau **REFUZAT**;
3. scrie în Excel ora intrării sau a ieșirii și, la ieșire, recalculează ETA-ul opririlor rămase.

## Instalare

Necesită Python 3.11+.

```bash
pip install -r req.txt
```

La prima pornire, EasyOCR descarcă modelele de recunoaștere (necesită internet). Calculul ETA folosește serviciul public OSRM, deci și el are nevoie de internet.

## Rulare

```bash
python app_gui.py
```

1. **Încarcă Excel**: alegi fișierul `Curse.xlsx`.
2. Click pe o poartă (**Gate Intrare** / **Gate Ieșire**) a unui depozit sau magazin și alegi poza camionului.
3. Rezultatul apare pe card. Dacă decide operatorul, apar butoanele **Override Manual** și **Respinge**.

**Fișierul Excel trebuie să fie închis** cât timp scanezi: Excel blochează fișierul și aplicația nu îl poate citi.

## Fișierul Excel

| Foaie | Coloane | Rol |
|---|---|---|
| `Locatii` | `location` (o literă a–z), `address`, `latitude`, `longitude` | depozitele și magazinele; coordonatele sunt necesare pentru OSRM |
| `Curse` | `trip_id`, `plate`, `origin`, `destinations`, `departure_time`, `depot_arrival` | o cursă: numărul camionului, depozitul de plecare (`origin`) și magazinele în ordine (`destinations`, ex. `cde`) |
| `Opriri` | `trip_id`, `stop_index`, `location`, `eta`, `actual_arrival`, `actual_departure`, `status`, `error_margin`, `updated_at` | completată de aplicație: o linie pentru fiecare magazin din cursă |

O locație e **depozit** dacă apare ca `origin` într-o cursă; altfel e **magazin**. Coloanele `depot_arrival` și `actual_departure` sunt adăugate automat la prima scriere, dacă lipsesc.

## Fluxul unei curse

| Poartă | Condiție | Ce se scrie în Excel |
|---|---|---|
| Depozit – intrare | camionul are o cursă nepornită din acest depozit | `Curse.depot_arrival` |
| Depozit – ieșire | cursa nu a pornit încă | `Curse.departure_time` + ETA pentru toate magazinele |
| Magazin – intrare | e **următorul** magazin din Excel și camionul **a ieșit pe poartă** de la oprirea anterioară | `Opriri.actual_arrival`, `status = arrived` |
| Magazin – ieșire | ultima intrare a camionului a fost chiar aici | `Opriri.actual_departure` + ETA recalculat pentru magazinele rămase |

ETA-ul se calculează **doar la ieșire** (din depozit sau din magazin). Orice abatere de la ordinea din Excel sau o poartă sărită e **refuzată**.

### Când decide operatorul

- numărul e citit, dar poza are probleme (neclară, întunecată, încredere OCR mică);
- camionul ajunge la magazin în afara marjei ETA. Marja e 15% din timpul de drum planificat (ex. 20 min de drum → ±3 min);
- OCR-ul nu a citit numărul: operatorul îl introduce de mână.

Aceeași trecere scanată din nou la **aceeași poartă** în 5 minute e marcată **DUPLICAT** și nu se scrie nimic.

## Ceasul aplicației

Orele scrise în Excel sunt cele din **CEAS SISTEM**, citite în momentul click-ului pe poartă. Ceasul merge în timp real și poate fi controlat pentru demo:

- **+5m / +15m / +1h**: sar timpul înainte;
- **Viteză 1× / 10× / 30×**: accelerează ceasul;
- **Sync Cursa**: mută ceasul la ETA-ul următoarei opriri.

## Structura proiectului

```
app_gui.py            interfața (Tkinter): porți, carduri, ceas
controller.py         poză → OCR → decizie → scriere în Excel
plate_recog/
  vision.py           calitatea pozei, găsirea plăcuței, citirea textului (EasyOCR)
  plate.py            formatele de numere românești, potrivirea cu numerele cunoscute
  scan.py             recunoașterea: numărul final + problemele găsite
  gate.py             regulile de trecere (PERMIS / OPERATOR / REFUZAT)
  storage.py          citirea curselor și opririlor pentru reguli
  config.py           toate setările și pragurile
excel_io.py           citirea și scrierea Excel (salvare sigură prin fișier temporar)
eta.py                calculul ETA
osrm.py               timpii de drum din OSRM
models.py             modelele de date (Locatie, Oprire, Cursa)
clock.py              ceasul simulat
```

## Recunoașterea numerelor (OCR)

Pipeline: verificarea calității pozei → găsirea regiunilor cu plăcuțe (contururi, zone albe, detectorul de text EasyOCR) → citirea textului pe mai multe variante ale imaginii (contrast, claritate, binarizare) → potrivirea cu formatele românești (`B 123 ABC`, `CJ 12 ABC`) și cu numerele care au cursă activă.

Măsurat pe **14 cadre etichetate manual** din înregistrări de zi și de noapte:

| Indicator | Rezultat |
|---|---|
| Număr citit corect | 12 / 14 (86%) |
| Acceptat automat, corect | 7 / 14 (50%), restul merge la operator |
| Acceptări automate greșite | **0** |
| Camion fără cursă acceptat automat ca altul | **0 / 14** |
| Timp per imagine (CPU) | ~5–12 s; încărcarea modelului ~7–11 s, o singură dată, în fundal la pornire |

Sistemul e calibrat să fie **prudent**: când nu e sigur, trimite la operator în loc să accepte greșit.

Limitări: rulează pe CPU, deci câteva secunde per poză; pozele de noapte sau cu plăcuța mică ajung des la operator. Pentru timpi sub o secundă ar fi nevoie de un detector dedicat de plăcuțe (ex. YOLO) și de GPU.

## Setări

Toate pragurile sunt în `plate_recog/config.py`, de exemplu:

- `DETECT_MAG_RATIO`, `OCR_DOUBLE_READ`: viteză față de acuratețe;
- `MIN_OCR_CONFIDENCE`, `MIN_AGREEMENT`: cât de sigur trebuie să fie OCR-ul ca să accepte automat;
- `DUPLICATE_WINDOW_MIN`: fereastra pentru scanări repetate.
