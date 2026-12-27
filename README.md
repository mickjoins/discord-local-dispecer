# 🤖 Discord Bridge (`v0.0.3` — OpenRouter + GroqCloud, fallback automat)

Un agent/dispecer AI ușor pentru **Raspberry Pi**, care conectează un canal privat de **Discord** cu modele LLM prin **OpenRouter** (prioritar), cu fallback automat pe **GroqCloud**. Rulează ca serviciu `systemd`, izolat per director (fiecare folder are propriile fișiere `.env` și propria unitate de serviciu).

## 📦 Ce conține acest repository (bootstrap)

În `v0.0.1`, repository-ul conține doar bootstrap-ul minim:
* `install.sh` — scriptul de instalare/generare a structurii proiectului.
* `README.md` — documentația de instalare și utilizare.
* `LICENSE` — licența MIT.

## 🛠️ Ce face `install.sh`

Rularea `./install.sh` pregătește local arhitectura proiectului **fără să suprascrie** fișierele locale deja completate (`.env`, `providers/groq.env`, `providers/openrouter.env`, `rol_agent.info`, `discord-agent.py`).

Scriptul:
* instalează `curl` și `uv` dacă lipsesc;
* creează directoarele `commands/`, `providers/`, `tests/`, `deploy/`;
* generează/actualizează șabloanele: `.gitignore`, `.env.example`, `providers/groq.env.example`, `providers/openrouter.env.example`, `deploy/discord-local-dispecer.service.example`;
* creează (dacă lipsesc) fișierele locale: `.env`, `providers/groq.env`, `providers/openrouter.env`, `rol_agent.info`, `discord-agent.py`;
* generează validatorul `tests/check_config.py` și unitatea `deploy/<nume-folder>.service`;
* pregătește mediul Python cu `uv` și rulează verificarea inițială de configurare.

### Structura generată local

* `commands/` — pachet pentru comenzile agentului (schelet în `v0.0.1`, pregătit pentru comenzi precum `!help`, `!check`).
* `providers/` — configurare LLM (`openrouter.env` + `groq.env`, cu șabloanele `*.env.example` și modulele Python).
* `tests/` — validator pre-pornire (`check_config.py`).
* `deploy/` — șablon și unitate `systemd` generate pentru folderul curent.
* `discord-agent.py` & `rol_agent.info` — entrypoint și rolul agentului.
* `.gitignore` & `.env.example` — protecție pentru secretele locale.

---

## 🚀 Instalare pe Raspberry Pi

```bash
git clone https://github.com/peviitor-ro/discord-local-dispecer
cd discord-local-dispecer
chmod +x install.sh
./install.sh
```

După rularea installer-ului:
1. Completează variabilele de configurare în fișierele locale (folosește **exact** numele de mai jos, deoarece codul Python le citește după aceste nume).

   **Fișier:** `.env`
   ```env
   DISCORD_TOKEN=
   DISCORD_CHANNEL_ID=
   DISCORD_USER_ID=
   COOLDOWN_SECONDS=2
   ```

   **Fișier:** `providers/groq.env`
   ```env
   GROQ_API_KEY=
   GROQ_MODEL="openai/gpt-oss-120b"
   MAX_INPUT_CHARS=8000
   MAX_OUTPUT_TOKENS=4096
   TIMEOUT_SECONDS=25
   ```

   **Fișier:** `providers/openrouter.env` (opțional; recomandat — e încercat primul)
   ```env
   OPENROUTER_API_KEY=
   OPENROUTER_MODEL="openrouter/free"
   MAX_INPUT_CHARS=8000
   MAX_OUTPUT_TOKENS=4096
   TIMEOUT_SECONDS=25
   ```

   > Completează doar valorile tale locale în aceste fișiere. Nu le publica în Git (`.env` și `*.env` sunt ignorate; în repo rămân doar `*.env.example`).

2. Validează configurarea: `uv run tests/check_config.py`
3. Installerul instalează și pornește automat serviciul `systemd` la final (în terminal real, cere `sudo`). Verifici cu `sudo systemctl status discord-bridge` și `sudo journalctl -u discord-bridge -f`.

> Notă: până completezi cel puțin o cheie de provider (`OPENROUTER_API_KEY` sau `GROQ_API_KEY`), `tests/check_config.py` va raporta configurarea incompletă (comportament normal).

În terminal real, installerul întreabă și **rolul agentului** (system promptul salvat în `rol_agent.info`, folosit de răspunsuri și de `!help`): ENTER lasă promptul implicit, iar un text custom îl înlocuiește. Pentru a schimba rolul mai târziu fără a pierde cheile existente, rulează `./install.sh --renew` (ENTER la fiecare pas păstrează valoarea curentă, inclusiv rolul).

### 🛡️ Gărzi de resurse (anti-spam & stabilitate)

| Variabilă | Fișier | Default | Rol |
| --- | --- | --- | --- |
| `COOLDOWN_SECONDS` | `.env` | `2` | Interval minim între mesajele acceptate (ceas monotonic); mesajele din această fereastră sunt ignorate, fără apel API. |
| `MAX_INPUT_CHARS` | `providers/groq.env` / `providers/openrouter.env` | `8000` | Limită de input; mesajele mai lungi sunt tăiate automat, cu avertisment scurt pe Discord. Valori peste `8000` pot depăși contextul modelelor gratuite Groq. |
| `TIMEOUT_SECONDS` | `providers/groq.env` / `providers/openrouter.env` | `25` | Timeout ferm pentru apelul HTTP; la expirare sau HTTP 429 (rate limit), se încearcă fallback-ul, iar dacă toate eșuează botul răspunde controlat. |

`tests/check_config.py` validează aceste valori și folosește defaulturile sigure de mai sus când lipsesc (cu avertisment). Pentru HTTP 429, timpul din header-ul `retry-after` este folosit intern pentru a prelungi cooldown-ul, fără a fi afișat pe Discord.

---

## 💬 Discord — setări (permisiuni minime, doar pe canal)

Botul **nu primește niciun privilegiu la nivel de server**. Permisiunile i se acordă **exclusiv pe canalul din `DISCORD_CHANNEL_ID`**.

### 1. Invită botul fără permisiuni pe server

În **Discord Developer Portal → OAuth2 → URL Generator**:
* **Scopes:** bifezi doar `bot` (nu `applications.commands` — nu există slash commands).
* **Bot Permissions:** lași **toate debifate** (linkul va avea `permissions=0`).

Link echivalent (înlocuiești `<APPLICATION_ID>` cu **Application ID** din pagina aplicației, nu ID-ul botului):

```
https://discord.com/oauth2/authorize?client_id=<APPLICATION_ID>&scope=bot&permissions=0
```

Discord va afișa un avertisment că botul nu are permisiuni — este exact ce dorim.

### 2. Acordă permisiuni DOAR pe canalul permis

1. Click dreapta pe canalul din `DISCORD_CHANNEL_ID` → **Edit Channel → Permissions** (*Editare canal → Permisiuni canal*).
2. La **Roles / Members**, adaugă **rolul botului** (Discord îl creează automat la invitare cu numele botului) sau selectează direct membrul botului.
3. Setează **doar** aceste 3 permisiuni pe ✅ **Allow**:
   * **View Channel** (*Vizualizare canal*) — să primească mesajele;
   * **Send Messages** (*Trimite mesaje*) — răspunsurile și indicatorul `typing...`;
   * **Read Message History** (*Citește istoricul mesajelor*) — recomandat.
4. Restul lasă **neutral** (sau ❌ Deny) și apasă **Save**. Nu bifa **Administrator**, **Manage Messages**, **Mention @everyone**, **Embed Links** sau **Attachments** — botul trimite doar text simplu, fără mențiuni.

Rezultat: botul nu vede și nu poate scrie în niciun alt canal din server. În plus, codul aplică allowlist strict: răspunde doar la mesajele lui `DISCORD_USER_ID` din `DISCORD_CHANNEL_ID`, iar restul sunt ignorate silențios.

### 3. Activează `Message Content Intent` (obligatoriu, nu e permisiune OAuth2)

În **Discord Developer Portal → Bot → Privileged Gateway Intents**, activează **`Message Content Intent`** (**ON**). Fără această setare, botul nu poate citi conținutul mesajelor, deci `!help`, `!check` și răspunsurile către providerii LLM nu vor funcționa.

### ID-uri necesare în `.env`

Cu **Settings → Advanced → Developer Mode ON**: click dreapta pe canal → **Copy Channel ID** (`DISCORD_CHANNEL_ID`) și click dreapta pe propriul avatar → **Copy User ID** (`DISCORD_USER_ID`).

După configurare, rulează `./install.sh` într-un terminal real: installerul pornește automat serviciul `systemd` (`sudo systemctl enable --now discord-bridge`). Apoi trimite un mesaj în canalul permis, urmat de `!help` / `!check`.

---

## ☁️ Provideri LLM — OpenRouter și GroqCloud

Ordinea de fallback este **explicită**: întâi **OpenRouter** (`providers/openrouter.env`), apoi **GroqCloud** (`providers/groq.env`). Dacă OpenRouter lipsește, nu are cheie, răspunde cu eroare/429/timeout/indisponibil, botul trece automat la Groq. În cadrul Groq, se încearcă modelul configurat, apoi lista de modele free din `providers/groq.py` (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`).

### OpenRouter (`OPENROUTER_API_KEY`)

1. Obține cheia din [OpenRouter → Keys](https://openrouter.ai/keys) (**Create API Key**); copiază-o imediat.
2. `./install.sh` o cere la instalarea nouă (pasul 5), fără s-o afișeze; se salvează în `providers/openrouter.env` cu `chmod 600`. Modelul implicit `openrouter/free` alege automat un model gratuit disponibil; îl poți schimba în `OPENROUTER_MODEL` (ex. `google/gemini-2.5-flash:free`).
3. > ⚠️ **NU lipi cheia în chat, GitHub Issue sau către vreun LLM/AI.** Dacă ai partajat-o, reseteaz-o imediat în OpenRouter.

### GroqCloud — setări (obținere `GROQ_API_KEY` și model)

Răspunsurile sunt generate prin [GroqCloud](https://console.groq.com/). Cheia API se obține din consolă și se introduce **doar** prin installer, în terminal real.

### 1. Obține cheia API

1. Autentifică-te în [Groq Console](https://console.groq.com/).
2. Mergi la **API Keys** → **`https://console.groq.com/keys`** → **Create API Key**.
3. Copiază cheia imediat (**se afișează o singură dată**); dacă o pierzi, generează alta și șterge-o pe cea veche.

> ⚠️ **NU lipi cheia în chat, GitHub Issue sau către vreun LLM/AI.** Dacă ai partajat-o deja, reseteaz-o imediat din Groq Console (*Delete* → *Create API Key*).

### 2. Introdu cheia în configurare

- La instalarea inițială, `./install.sh` o cere la **pasul 4 (`GROQ_API_KEY`)**, fără să o afișeze.
- Pentru a o schimba ulterior, rulează `./install.sh --renew` într-un terminal real (TTY) și introdu noua cheie la pasul 4 (pasul 5 e pentru OpenRouter); ENTER păstrează valoarea veche, neafișată.

Cheia este salvată în `providers/groq.env` cu permisiuni `chmod 600` și nu e urmărită de Git (în repo rămâne doar `providers/groq.env.example`).

### 3. Modelul activ (`GROQ_MODEL`)

Modelul default în `providers/groq.env.example` este `GROQ_MODEL="openai/gpt-oss-120b"`, recomandat de Groq ca înlocuitor pentru `llama-3.3-70b-versatile` (retras la 16.08.2026 pentru conturile free/developer → `HTTP 404`). Dacă vrei alt model, verifică lista de modele active și [deprecierile](https://console.groq.com/docs/deprecations) înainte de a schimba valoarea în `providers/groq.env`.

### 4. Verificare

Trimite **`!check`** în canalul permis: trebuie să răspundă cu `✅ Conexiune LLM: OK (openrouter)` sau `✅ Conexiune LLM: OK (groq)`, latență, modelul care a răspuns efectiv și `pong`. La **HTTP 429** (limită de rată / cotă gratuită), se încearcă următorul provider/model; dacă toate eșuează, botul răspunde controlat și prelungește automat cooldown-ul cu timpul din `retry-after`.

---

## ⬆️ Upgrade de la `v0.0.2` la `v0.0.3` (`install.sh --upgrade`)

Dacă ai deja o instalare `v0.0.2` funcțională, **nu folosi `--version`** (acela e distructiv și șterge cheile). Rulează în terminal real (TTY):

```bash
git pull
chmod +x install.sh
./install.sh --upgrade
```

Ce face `--upgrade`:
* **păstrează intacte** `.env`, `providers/groq.env` și `rol_agent.info` (inclusiv `DISCORD_TOKEN`, `DISCORD_CHANNEL_ID`, `DISCORD_USER_ID`, `GROQ_API_KEY`, `GROQ_MODEL`, cooldown și rolul personalizat);
* generează doar **fișierele lipsă** (`providers/openrouter.env.example`, `providers/openrouter.env`) și actualizează fișierele de sistem/serviciu din repo;
* **întreabă doar `OPENROUTER_API_KEY`** (fără s-o afișeze); ENTER o lasă goală, caz în care botul continuă să folosească Groq ca și până acum;
* revalidază configurarea (`tests/check_config.py`), rulează testele unitare și reîncarcă serviciul `systemd`.

După upgrade, Validatorul acceptă **cel puțin un provider configurat** (Groq sau OpenRouter), deci o instalare v0.0.2 cu doar `GROQ_API_KEY` rămâne validă. Pentru a adăuga cheia OpenRouter mai târziu: `./install.sh --renew` (ENTER la toate celelalte pasuri păstrează valorile curente).

> Pentru a schimba toate valorile (inclusiv rolul agentului), folosește `./install.sh --renew`. `--upgrade` și `--renew` nu pot fi combinate și ambele necesită terminal real (nu agent/LLM/CI).

---

## 🔄 Schimbarea versiunii (`--version`)

Pentru a trece pe o altă versiune, rulează installerul cu `--version`:

```bash
./install.sh --version=v0.0.2      # sau --version v0.0.2
./install.sh --version=v0.0.1      # bootstrap-ul original
./install.sh --version=latest      # ultimul cod de pe main
```

> ⚠️ **Operație distructivă (clean slate):** se șterge **tot** din folderul proiectului, inclusiv `.env`, `providers/groq.env`, `providers/openrouter.env` și `rol_agent.info` (cheile reale se pierd), păstrând doar `.git`. În terminal real se cere confirmarea `🔐 Sigur? [y/N]`; în script/CI folosește `--yes` (ex. `./install.sh --version=v0.0.2 --yes`).

După aplicarea sursei, installerul **acelei versiuni** rulează automat, deci nu rămâi cu un folder incomplet:

| Țintă | Ce obții |
| --- | --- |
| `v0.0.1` | Tagul conține doar `install.sh`, `README.md`, `LICENSE`; installerul lui v0.0.1 generează structura, `.env.example`, `tests/check_config.py`, unitatea `systemd` și un **`discord-agent.py` stub** (nu e încă agentul Discord/Groq). **Nu** cere chei și **nu** pornește `systemd`: completează `.env` / `providers/groq.env` și urmează pașii afișați la final. Dacă ai serviciul `discord-bridge` pornit de pe v0.0.2, oprește-l întâi (`sudo systemctl stop discord-bridge`). |
| `v0.0.2` | Arborele complet al tag-ului + installerul v0.0.2 (configurare, serviciu `systemd`, teste). |
| `latest` | Bootstrap-ul de pe `main` (3 fișiere) + installerul de pe `main`, care regenerează restul. |

Tagurile prezente local în Git se extrag **offline**; `latest` și tagurile absente local se descarcă de pe GitHub (necesită rețea). Comanda simplă `./install.sh` și `./install.sh --renew` **nu** ating versiunea instalată.

---

## 📄 Licență

Distribuit sub licența **MIT**. Vezi fișierul `LICENSE`.
