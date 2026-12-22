# ČEZ Distribuce – integrace pro Home Assistant

<img height="90" alt="Logo ČEZ" src="https://github.com/user-attachments/assets/cf5f5141-946a-4303-a515-2a65bd3a5efe" />

[![✅ HACS Validation](https://github.com/MattXcz/CEZ/actions/workflows/hacs.yaml/badge.svg?branch=main)](https://github.com/MattXcz/CEZ/actions/workflows/hacs.yaml)
[![🔍 Code Quality](https://github.com/MattXcz/CEZ/actions/workflows/quality.yaml/badge.svg)](https://github.com/MattXcz/CEZ/actions/workflows/quality.yaml)
[![🏠 Home Assistant Validation](https://github.com/MattXcz/CEZ/actions/workflows/hassfest.yaml/badge.svg)](https://github.com/MattXcz/CEZ/actions/workflows/hassfest.yaml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)

Integrace pro Home Assistant, která získává data z portálu [ČEZ Distribuce](https://dip.cezdistribuce.cz) a z aplikace [Proud](https://www.cezdistribuce.cz/proud).

Umožňuje sledovat stav HDO, odečty elektroměru, spotřebu, cenu elektřiny, poruchy a plánované odstávky. U chytrých elektroměrů podporuje také import hodinové spotřeby a dodávky do dlouhodobých statistik Home Assistantu.

[![Buy me a beer](https://img.shields.io/badge/Buy_me_a_beer-Odměň_mě_pivkem-yellow?style=for-the-badge&logo=buy-me-a-coffee&logoColor=black)](https://www.buymeacoffee.com/mattxcz)

## Ukázky

### Spotřeba

<img width="1615" height="485" alt="Graf spotřeby v Home Assistantu" src="https://github.com/user-attachments/assets/3642cec5-063c-4aa2-a0e4-c6796b6320fa" />

### Přetoky a výroba

<img width="1455" height="914" alt="Graf přetoků a výroby v Home Assistantu" src="https://github.com/user-attachments/assets/8a5e63be-1f50-4ab0-98f9-30f6acd0f104" />

## Instalace

### Instalace přes HACS

[![Otevřít repozitář v HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?category=Integration&owner=mattxcz&repository=CEZ)

1. Otevřete **HACS → Integrace → ⋮ → Vlastní repozitáře**.
2. Přidejte URL tohoto repozitáře a jako kategorii zvolte **Integrace**.
3. Vyhledejte integraci **ČEZ** a nainstalujte ji.
4. Restartujte Home Assistant.
5. Přejděte do **Nastavení → Zařízení a služby → Přidat integraci → ČEZ**.

### Ruční instalace

1. Zkopírujte složku `custom_components/cez` do adresáře `config/custom_components/` ve své instalaci Home Assistantu.
2. Restartujte Home Assistant.
3. Přejděte do **Nastavení → Zařízení a služby → Přidat integraci → ČEZ**.

## Nastavení

Po přidání integrace zvolíte způsob přihlášení:

- **E-mailem a heslem** – všechny funkce (odečty, HDO, ceny, hodinová data, odstávky). Postup níže.
- **Přes Google, Apple nebo v prohlížeči** – pro účty bez hesla k ČEZ. Jen hodinová
  spotřeba/dodávka a odstávky, viz [Přihlášení přes Google nebo Apple](#přihlášení-přes-google-nebo-apple).

Při přihlášení e-mailem a heslem zadejte:

- **Uživatelské jméno** – e-mail používaný pro přihlášení k portálu ČEZ Distribuce.
- **Heslo** – heslo k portálu ČEZ Distribuce.

Přihlášení probíhá přes přihlašovací službu ČEZ (CAS). Po ověření údajů se
portál vrací přes endpoint `common-api?path=/common/header`, který založí
kontext portálové relace. Teprve potom integrace načte API token a seznam
odběrných míst. Návrat na kořenovou stránku `/irj/portal` se nepoužívá, protože
může skončit chybou HTTP 404 ještě před dokončením inicializace portálu.

Pokud máte více odběrných míst, průvodce vás vyzve k výběru konkrétního místa.
Při výběru HDO signálu nastavíte také:

- **Cenu VT (Kč/kWh)**
- **Cenu NT (Kč/kWh)**

Ceny můžete kdykoliv změnit přes **Nastavení → Zařízení a služby → ČEZ → Konfigurovat** (ikona ozubeného kola u položky odběrného místa). Po uložení se integrace sama znovu načte. U odběrných míst typu výroba/mikrozdroj tato volba není, protože nemají cenový senzor.

### Přihlášení přes Google nebo Apple

ČEZ umožňuje přihlásit se účtem Google nebo Apple. Home Assistant se ale nemůže
přihlásit ke Google/Apple sám a ČEZ nedovoluje přesměrovat přihlášení zpět do
Home Assistantu. Proto se přihlásíte v prohlížeči a výsledek ručně předáte:

1. V průvodci zvolte **Přes Google, Apple nebo v prohlížeči**.
2. Na **počítači** otevřete zobrazený odkaz a přihlaste se, jak jste zvyklí.
3. Prohlížeč pak zkusí otevřít adresu `cda://validation/?code=...` (adresu
   aplikace Proud) a zdánlivě se nic nestane. Tuto adresu zkopírujte:
   - **Firefox:** je v adresním řádku.
   - **Chrome/Edge:** před přihlášením otevřete Nástroje pro vývojáře (F12) →
     Síť a zaškrtněte *Zachovat protokol*. Po přihlášení u posledního požadavku
     `authorize` se stavem 302 zkopírujte hlavičku odpovědi `Location`.
4. Adresu vložte do průvodce **co nejdřív** – kód platí jen krátce. Když
   vyprší, průvodce vytvoří nový odkaz a stačí se přihlásit znovu (ČEZ si
   přihlášení v prohlížeči pamatuje, takže to bývá na jedno kliknutí).
5. Zadejte EAN, číslo obchodního partnera (předvyplní se z účtu, pokud ho ČEZ
   poskytne) a typ odběrného místa (spotřeba / výroba). Průvodce ověří, že pro
   ně ČEZ vrací hodinová data.

Odkaz neotevírejte na telefonu s nainstalovanou aplikací Proud – ta si kód
převezme sama a do Home Assistantu ho nedostanete.

Integrace neukládá údaje ke Google/Apple, jen přístupový (refresh) token ČEZ.
Když ho ČEZ odmítne (vyprší, odhlásíte se ze všech zařízení…), Home Assistant
nabídne **opětovné přihlášení** stejným postupem. Každé odběrné místo se
přihlašuje samostatně.

Omezení: bez přihlášení do portálu nejsou dostupné **odečty, HDO, cena
a odhad stavu elektroměru**. K dispozici je hodinová spotřeba nebo dodávka
v dlouhodobých statistikách (Energy dashboard, viz [Hodinová spotřeba](#hodinová-spotřeba)),
u výroby senzor celkové dodávky, odstávky a diagnostické senzory. Pokud
chcete všechny funkce a ČEZ vám u účtu umožní nastavit heslo (např. přes
*Zapomenuté heslo* na přihlašovací stránce), použijte přihlášení e-mailem
a heslem.

### Více odběrných míst

Každé odběrné místo (EAN) je v Home Assistantu samostatná položka integrace.
Pro další EAN přidejte integraci znovu přes **Nastavení → Zařízení a služby →
ČEZ → Přidat položku**, zadejte stejné přihlašovací údaje a v průvodci vyberte
další odběrné místo. Pokud vyberete EAN, který už je nakonfigurovaný, průvodce
skončí hláškou, že odběrné místo je již nakonfigurováno.

### Účet s více prostředími (Domácnost a Podnikatel)

Pokud máte pod jedním e-mailem více prostředí portálu, například osobní účet
(**Domácnost**) a podnikatelský účet (**Podnikatel**), portál po přihlášení
v prohlížeči nabídne jejich výběr. Integrace tento krok provádí automaticky:

- Po přihlášení zkontroluje, zda portál výběr prostředí vyžaduje
  (`landing?path=check`). U účtů s jedním prostředím se nic dalšího neděje.
- V průvodci přidáním integrace načte odběrná místa ze všech prostředí a u
  každého místa zobrazí, do kterého prostředí patří.
- Do konfigurace uloží prostředí a partnera vybraného odběrného místa a při
  každém dalším přihlášení vybere právě toto prostředí.
- U položek vytvořených ve starší verzi integrace, které prostředí uložené
  nemají, integrace při startu sama dohledá prostředí, ve kterém je jejich EAN
  vidět, a uloží ho.

Například podnikatelský účet s jedním EAN a osobní účet se třemi EAN tak budou
v Home Assistantu čtyři položky integrace se stejnými přihlašovacími údaji.

### Změna hesla a rekonfigurace

- Pokud portál odmítne uložené heslo, Home Assistant nabídne **opětovné
  přihlášení** a vyzve vás k zadání nového hesla.
- Přes **⋮ → Překonfigurovat** u položky integrace můžete změnit e-mail
  a heslo. Integrace přitom znovu dohledá prostředí portálu, ve kterém je
  odběrné místo vidět. Samotné odběrné místo (EAN) změnit nelze, protože jsou
  na něj navázané entity i dlouhodobé statistiky. Pro jiné odběrné místo
  přidejte novou položku integrace.

## Dostupné entity

| Entita | Typ | Popis |
| --- | --- | --- |
| `sensor.stav_hdo` | Senzor | Aktuální stav HDO – **VT** nebo **NT** |
| `sensor.spinani_hdo_dnes` | Senzor | Počet intervalů NT pro dnešní den; podrobný rozpis je dostupný v atributech |
| `sensor.spotreba_vt` | Senzor (kWh) | Stav elektroměru ve vysokém tarifu z posledního odečtu (viz [Stav elektroměru a odečty](#stav-elektroměru-a-odečty)) |
| `sensor.spotreba_nt` | Senzor (kWh) | Stav elektroměru v nízkém tarifu z posledního odečtu |
| `sensor.celkova_spotreba` | Senzor (kWh) | Celkový odběr aktivní energie z posledního odečtu – součet VT a NT |
| `sensor.odhadovany_stav_elektromeru` | Senzor (kWh) | Poslední odečet (VT+NT) + hodinová spotřeba od data odečtu; jen u chytrých elektroměrů |
| `sensor.odhadovany_stav_elektromeru_vt` | Senzor (kWh) | Odhad stavu registru VT – spotřeba od odečtu rozdělená podle plánu HDO (viz [Odhad VT/NT podle HDO](#odhad-vtnt-podle-hdo)) |
| `sensor.odhadovany_stav_elektromeru_nt` | Senzor (kWh) | Odhad stavu registru NT – spotřeba od odečtu rozdělená podle plánu HDO |
| `sensor.aktualni_cena` | Senzor (Kč/kWh) | Aktuální cena podle stavu HDO; ceny VT a NT se nastavují při přidání a lze je změnit přes **Konfigurovat** |
| `sensor.vysoky_tarif_start` | Senzor | Začátek aktuálního nebo nejbližšího období VT |
| `sensor.vysoky_tarif_konec` | Senzor | Konec aktuálního nebo nejbližšího období VT |
| `sensor.nizky_tarif_start` | Senzor | Začátek aktuálního nebo nejbližšího období NT |
| `sensor.nizky_tarif_konec` | Senzor | Konec aktuálního nebo nejbližšího období NT |
| `sensor.odpocet_do_konce_vysokeho_tarifu` | Senzor (min) | Počet minut do konce aktuálního nebo nejbližšího období VT; ve výchozím stavu je skrytý |
| `sensor.odpocet_do_konce_nizkeho_tarifu` | Senzor (min) | Počet minut do konce aktuálního nebo nejbližšího období NT; ve výchozím stavu je skrytý |
| `binary_sensor.porucha_odstavka` | Binární senzor | Hlášená porucha nebo plánovaná odstávka |
| `sensor.hodinova_data_spotreby_k` | Diagnostický senzor | Konec poslední hodiny spotřeby importované do dlouhodobých statistik |
| `sensor.spotreba_dnes`, `sensor.spotreba_vcera` | Senzor (kWh) | Spotřeba za den z hodinových dat (lokální čas HA) |
| `sensor.spotreba_tento_mesic`, `sensor.spotreba_minuly_mesic` | Senzor (kWh) | Spotřeba za kalendářní měsíc z hodinových dat |
| `sensor.spotreba_posledni_hodina` | Senzor (kWh) | Spotřeba nejnovější hodiny, kterou ČEZ dodal; začátek hodiny je v atributu `zacatek_hodiny` |

Denní a měsíční součty se počítají z hodinových dat (jen chytré elektroměry).
ČEZ je dodává se zpožděním, typicky den, takže **dnes** bývá neznámé
a **včera** může být do odpoledne neúplné – pokrytí ukazují atributy
`hodin_dat`, `hodin_celkem` a `kompletni`. Do Energy dashboardu přidávejte
dlouhodobou statistiku `cez:<ean>_consumption`, ne tyto senzory.

Při [přihlášení přes Google nebo Apple](#přihlášení-přes-google-nebo-apple)
se místo senzorů z odečtů a HDO vytvoří `sensor.celkova_spotreba_hodinova_data`
(součet hodinových dat od nejstarší dohledané hodiny) a součty výše.

### Výroba a mikrozdroj

Pokud přidáte odběrné místo typu **Výroba**, **Mikrozdroj** nebo **Výrobna bez licence** (FVE; `typ` `V`, `M` nebo `B` z `get_supply_points`), vytvoří se jiná sada entit:

- nevytvoří se HDO a tarifové senzory ani `sensor.spotreba_vt` a `sensor.spotreba_nt`, protože se netýkají dodávky do sítě;
- místo `sensor.celkova_spotreba` se vytvoří `sensor.celkova_dodavka_do_site`;
- vytvoří se diagnostická entita `sensor.hodinova_data_dodavky_k`;
- součty z hodinových dat se jmenují `sensor.dodavka_dnes`, `sensor.dodavka_vcera`,
  `sensor.dodavka_tento_mesic`, `sensor.dodavka_minuly_mesic` a `sensor.dodavka_posledni_hodina`.

Podrobnosti o výpočtu dodávky do sítě najdete v části [Celková dodávka do sítě](#celková-dodávka-do-sítě).

## Stav elektroměru a odečty

`sensor.spotreba_vt`, `sensor.spotreba_nt` a `sensor.celkova_spotreba` přebírají hodnoty z **historie odečtů** na portálu ČEZ Distribuce (stejné jako v aplikaci Proud v sekci odečtů). U většiny odběrných míst přibývá nový odečet jen jednou měsíčně nebo při fakturaci, takže tyto senzory mohou být i několik týdnů staré – datum odečtu je v atributu `datum_odectu`. Denní stavy registrů, které vidíte na webu Portálu naměřených dat, integrace zatím načíst neumí.

Průběžnou spotřebu najdete:

- ve statistice `cez:<ean>_consumption` (hodinová data, viz [Hodinová spotřeba](#hodinová-spotřeba)) – bez rozlišení VT/NT,
- v senzoru `sensor.odhadovany_stav_elektromeru`, který k poslednímu odečtu (VT+NT) přičítá hodinovou spotřebu od data odečtu. Mění se jednou denně, protože ČEZ hodinová data zveřejňuje zpětně, obvykle kolem 1:00 v noci za celý předchozí den. Atributy ukazují použitý odečet, přírůstek od odečtu a konec hodinových dat. Atributy `chybejici_hodiny` a `nulove_hodiny` ukazují, kolik hodin od odečtu ve statistice chybí nebo má podezřele nulovou spotřebu (3 a víc hodin po sobě) – v tom případě je odhad podhodnocený. Integrace jednou denně kontroluje statistiku za posledních 62 dní a když v ní najde díru, stáhne hodinová data od toho místa znovu (ČEZ je někdy doplní se zpožděním, typicky kolem změny sazby).

### Odhad VT/NT podle HDO

Hodinová data tarif nerozlišují, ale plán spínání HDO známe. `sensor.odhadovany_stav_elektromeru_vt` a `sensor.odhadovany_stav_elektromeru_nt` proto každou hodinu spotřeby od posledního odečtu rozdělí podle toho, kolik minut z ní podle plánu HDO připadá na NT, a přičtou ji k odečtenému stavu VT, resp. NT. Součet obou senzorů vždy odpovídá `sensor.odhadovany_stav_elektromeru`. Při novém odečtu se oba srovnají na skutečný stav. Stejně jako součtový odhad se mění jednou denně – ČEZ hodinová data zveřejňuje zpětně, obvykle kolem 1:00 v noci za celý předchozí den.

Jde o odhad:

- uvnitř hodiny se počítá s rovnoměrnou spotřebou (např. hodina 22:00–23:00 s NT od 22:35 jde z 25/60 do NT),
- skutečné sepnutí relé se od plánu může o pár minut lišit,
- portál ukazuje plán HDO jen pro dnešek a několik dní dopředu, ale hodinová data za daný den přijdou až druhý den kolem 1:00, kdy už ho portál neukazuje. Integrace si proto plán každého dne uloží, dokud je ještě aktuální (až rok zpět), a v ustáleném stavu tak počítá podle skutečného plánu. Plán stejného dne v týdnu použije jen pro dny, které nezná – typicky dny mezi posledním odečtem a prvním spuštěním této verze. Kolik dní bylo spočítáno podle skutečného plánu a kolik podle dne v týdnu, ukazují atributy `dny_s_planem_hdo_z_portalu` a `dny_s_planem_podle_dne_v_tydnu`.

Atributy `posledni_den` a `posledni_den_spotreba_kwh` ukazují odhad spotřeby v daném tarifu za poslední den s hodinovými daty. Senzory jsou nedostupné u jednotarifních sazeb (odečet bez NT) a dokud integrace nezná žádný plán HDO.

### Denní registry VT/NT

Přesné denní stavy registrů VT/NT nabízí API aplikace Proud jen u části odběrných míst (sestava 17); u měření typu C ji `pnd/status` nenabízí, i když web Portálu naměřených dat registry ukazuje. Integrace proto jednou po startu stáhne malý vzorek každé sestavy, kterou `pnd/status` nabídne a jejíž význam zatím neznáme, a zaloguje ho (řádky `pnd/data sonda assemblyCode=…`). Diagnostická entita `sensor.hodinova_data_spotreby_k` ukazuje typ měření (`pnd_typ_mereni`), dostupnost sestavy 17 (`pnd_denni_registry_17_nabizeny`) a krátké shrnutí sond (`pnd_sondy_kodu`).

## Hodinová spotřeba

> [!IMPORTANT]
> Tato funkce vyžaduje chytrý elektroměr a používá neoficiální, reverzně analyzované API mobilní aplikace **Proud**, které je odlišné od API portálu `dip.cezdistribuce.cz`. ČEZ může toto API kdykoliv změnit bez předchozího upozornění. U odběrných míst bez chytrého elektroměru se import hodinových dat tiše přeskočí a ostatní části integrace fungují beze změny.

Pokud máte chytrý elektroměr, integrace stahuje hodinovou spotřebu a ukládá ji jako dlouhodobou statistiku Home Assistantu:

```text
cez:<ean>_consumption
```

ČEZ hodinová data zveřejňuje zpětně, obvykle kolem 1:00 v noci za celý předchozí den. Statistika i diagnostická entita `sensor.hodinova_data_spotreby_k` proto během dne končí na včerejší půlnoci – to je očekávané chování.

Statistiku lze zobrazit například pomocí karty **Graf statistik** nebo ji přidat jako zdroj do Energy dashboardu.

#### Fallback přes Portál naměřených dat

Pokud MEPAS/AWS gateway pro přihlášený účet vrátí HTTP 403, integrace při
přihlášení e-mailem a heslem může stejný 15minutový profil spotřeby stáhnout
přes PND portál (`idAssembly: -1001`) s existující portálovou CAS session.
Hodnoty se převedou z kW na kWh a agregují se přesně stejně jako u MEPAS dat.

Fallback se použije jen po 403 z `pnd/data`. Pokud MEPAS funguje, chování se
nemění. Portálová metadata `idDeviceSet` a `electrometerId` se při nastavení
dohledají z PND `window/definition`; pokud není jednoznačné přiřazení k EAN,
integrace ho nehá dá, zapíše warning a fallback se nepokusí použít.

Fallback nepřestává obnovovat odečty, HDO ani ostatní entity; chyba se loguje
jako warning. PND zveřejňuje data se zpožděním (typicky D-1), desetinná čárka,
čas `24:00`, chybějící intervaly a DST 23/25 hodinové dny jsou zpracovány.
Neúplná hodina se do statistik neimportuje.

Pro výrobu/mikrozdroj je v kódu připraven samostatný profil exportu `-A`
(assembly `-1003`). Reálné ověření na účtu s mikrozdrojem zatím chybí; pokud
na tomto profilu přijde ověřitelný výstup, lze ho zahrnout stejnou cestou.

Ukázka YAML konfigurace karty `statistics-graph`:

```yaml
type: statistics-graph
grid_options:
  columns: 24
  rows: 3
entities:
  - cez:812345678910111213_consumption
days_to_show: 3
period: hour
chart_type: bar-stack
stat_types:
  - change
```

Diagnostickou entitu **Hodinová data spotřeby k** najdete v **Nastavení → Zařízení a služby → ČEZ → zařízení**. Pokud se její hodnota přestane posouvat, import hodinové spotřeby pravděpodobně vázne. V takovém případě zkontrolujte log komponenty `custom_components.cez.coordinator`.

K ručnímu ověření a ladění bez spuštěného Home Assistantu slouží skript `scripts/test_pnd_consumption.py`. Podrobnosti jsou uvedené v komentářích přímo ve skriptu.

Za reverzní analýzu aplikace Proud a první implementaci děkuji Romanu Vohradníkovi.

## Frekvence aktualizací

Data se aktualizují **každou hodinu**. Odečty elektroměru jsou na straně ČEZ obvykle dostupné jednou denně. Hodinová spotřeba za předchozí den se na straně ČEZ objeví obvykle kolem 1:00, integrace ji tedy načte při nejbližší hodinové aktualizaci – typicky mezi 1:00 a 2:00.

## Celková dodávka do sítě

Pokud máte FVE nebo mikrozdroj, dodávka (přetok) do sítě je vedena jako samostatné odběrné místo s jiným EAN. V odpovědi `get_supply_points` má toto místo `typ` `V` (**Výroba**), `M` (**Mikrozdroj**) nebo `B` (**Výrobna bez licence**).

Integraci přidejte znovu přes **Nastavení → Zařízení a služby → ČEZ → Přidat zařízení** a v průvodci vyberte výrobní odběrné místo. Vytvoří se samostatná položka konfigurace:

- bez HDO a tarifových senzorů;
- se senzorem `sensor.celkova_dodavka_do_site`;
- s hodinovou statistikou `cez:<ean>_production`.

### Zdroj dat pro celkovou dodávku

Historie odečtů z portálu (`meter-reading-history`, pole `stavVt` a `stavNt`) vrací i pro výrobní EAN registry **odběru** stejného elektroměru (`+E VT/NT`). Jde tedy o stejné hodnoty, jaké poskytuje spotřební EAN. Registr dodávky (`−E`) v této historii dostupný není; denní stav registru je viditelný pouze na Portálu naměřených dat.

Verze 2.0.7 tyto odečty sčítala jako „dodávku“, a proto výsledná hodnota v kWh odpovídala celkové spotřebě. Od verze 2.0.8 je `sensor.celkova_dodavka_do_site` kumulativním součtem hodinové dodávky z `pnd/data` s `assemblyCode` `06`. Jde o stejná data, která se ukládají do statistiky `cez:<ean>_production`.

Je proto potřeba počítat s následujícím chováním:

- Hodnota se sčítá od nejstarší hodiny, kterou se podařilo získat. Při prvním spuštění se integrace pokusí dohledat až tři roky historie podle toho, odkdy je chytrý elektroměr dostupný.
- Nejde o stav registru `−E` od instalace elektroměru. Od hodnoty na Portálu naměřených dat se proto může lišit o dodávku před začátkem dostupné historie.
- Rozsah součtu zobrazují atributy `od` a `do`. Atribut `statistic_id` odkazuje na příslušnou dlouhodobou statistiku.
- Do **Energy dashboardu** doporučujeme přidat přímo statistiku `cez:<ean>_production` jako **Vrácení do sítě**, protože obsahuje celou dostupnou hodinovou historii.
- Entita zůstává ve stavu `unknown`, dokud se hodinová dodávka nenaimportuje. Pokud tento stav přetrvává, zkontrolujte diagnostickou entitu **Hodinová data dodávky k** a log integrace.

### Ověření `assemblyCode`

Pokud víte, který `assemblyCode` vrací přímo stav registru `−E`, můžete pomoci s dalším vývojem. Spusťte:

```bash
scripts/test_pnd_consumption.py --ean <výrobní EAN> --assembly 02,04,06,08,10,12
```

Skript stáhne všechny uvedené kódy a vypíše srovnávací tabulku obsahující jednotku, časový krok, první a poslední hodnotu a součet. Anonymizovaný výstup prosím přiložte k issue #30.

MEPAS gateway nabízí pro výrobní a mikrozdrojové EAN samostatnou sadu sudých hodnot `assemblyCode` (`02`, `04`, `06`, `08`, `10`, `12`) jako protějšek liché sady používané u spotřeby (`01`, `03`, `05`, `07`, `09`, `11`) na stejném partnerovi. Seznam dostupný pro váš účet zjistíte příkazem:

```bash
scripts/test_pnd_consumption.py --status
```

Kód `05` u výrobního EAN vrací HTTP 400. Integrace proto používá kód `06`, který podle živého ověření v issue #24 vrací přímo hodinovou energii v kWh. Jde o stejný vzor jako u kódu `05` pro spotřebu; hodnoty byly potvrzeny křížovou kontrolou proti kódu `02`, který poskytuje 15minutový výkon v kW obdobně jako kód `03` u spotřeby.

## Řešení problémů

### Chyby při přihlášení

| Hláška | Význam a řešení |
| --- | --- |
| Nesprávné přihlašovací údaje | Portál odmítl e-mail nebo heslo. Ověřte je přihlášením na [dip.cezdistribuce.cz](https://dip.cezdistribuce.cz/). |
| Portál ČEZ Distribuce po přihlášení vyžaduje akci | Portál chce potvrdit nové podmínky používání nebo smlouvu, případně se nepodařilo vybrat prostředí. Přihlaste se jednou na [dip.cezdistribuce.cz](https://dip.cezdistribuce.cz/) v prohlížeči, potvrďte požadovaný krok a zkuste to znovu. Už nakonfigurovaná integrace se po potvrzení obnoví sama. |
| Odběrné místo této integrace není vidět v žádném prostředí portálu | EAN položky integrace už pod tímto účtem není dostupný v žádném prostředí. Zkontrolujte účet na portálu, případně položku překonfigurujte nebo přidejte znovu. |
| Přihlášení proběhlo, ale portál nevrací žádná odběrná místa | Účet se přihlásil, ale portál ČEZ Distribuce k němu nemá přiřazené žádné odběrné místo. Přihlaste se na [dip.cezdistribuce.cz](https://dip.cezdistribuce.cz/) v prohlížeči a ověřte, že svá odběrná místa vidíte, případně je přidejte. Samotný účet Můj ČEZ (ČEZ Prodej) nestačí a odběrné místo musí ležet v distribučním území ČEZ Distribuce, ne PREdistribuce (Praha) ani EG.D (jižní Morava, jižní Čechy). |
| Portál ČEZ Distribuce je dočasně nedostupný | Portál místo dat vrátil svou úvodní stránku „Distribuční portál“ (typicky v noci při údržbě). Nic nastavovat netřeba, integrace si ponechá poslední známá data a při další aktualizaci to zkusí znovu. Hlásit do issue má smysl jen tehdy, když to trvá déle než několik hodin. |
| Nepodařilo se připojit k ČEZ API | Portál nebo síť nejsou dostupné, nebo se změnil přihlašovací proces. Home Assistant nastavení integrace zkouší opakovat automaticky; pokud problém přetrvává, zapněte debug logování. |

### Chyby za běhu

| Hláška v logu | Význam a řešení |
| --- | --- |
| Portál odmítl uložené UID odběrného místa (ZDIP-360) | Portál pro stejný EAN vrací jiné interní UID, než má integrace uložené. Integrace nové UID sama dohledá podle EAN, ověří ho načtením odečtů a uloží do konfigurace. Pokud se to nepodaří (EAN není pod účtem vidět nebo k němu chybí oprávnění), zkontrolujte odběrné místo na [dip.cezdistribuce.cz](https://dip.cezdistribuce.cz/) a integraci překonfigurujte – překonfigurování UID také obnoví. |

### Debug logování

Do souboru `configuration.yaml` přidejte:

```yaml
logger:
  logs:
    custom_components.cez: debug
```

Po uložení konfigurace restartujte Home Assistant a následně zkontrolujte protokol.
Při neplatné JSON odpovědi se v debug logu zobrazí stav HTTP, cílový host a
cesta, názvy query parametrů, informace o přesměrování a bezpečný popis
struktury případné HTML stránky (například názvy polí formuláře). Surové tělo
odpovědi, hodnoty formulářových polí, cookies ani autorizační hlavičky se do
tohoto diagnostického záznamu nevypisují. Před odesláním logu přesto
zkontrolujte celý výpis a odstraňte všechny osobní údaje nebo přístupové údaje.

U účtů s více prostředími hledejte v logu řádky `Landing check:` a
`Výběr prostředí:`. Ukazují, zda portál výběr vyžadoval a která prostředí
nabídl; jména ani čísla partnerů se do nich nevypisují.


### Intervaly přes půlnoc

Integrace správně slučuje navazující intervaly NT přes půlnoc. Například `22:00–24:00` a `00:00–00:16` vyhodnotí jako jeden souvislý interval `22:00–00:16`.

## Důležité informace

- Integrace využívá neoficiální REST API portálu ČEZ Distribuce a mobilní aplikace Proud.
- API i struktura odpovědí se mohou bez předchozího upozornění změnit.
- V případě problémů nejprve ověřte, zda používáte nejnovější verzi integrace, a přiložte relevantní debug log.
