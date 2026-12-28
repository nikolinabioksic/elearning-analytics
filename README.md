# E-Learning Analytics (FastAPI + MongoDB + Redis)

Kontejnerizirani sustav za analitiku e-learning aktivnosti izgrađen s **FastAPI**, **MongoDB 7.0** i **Redis 7.2-alpine**. Sustav podržava agregacijske upite, složene indekse, *cache-aside* predmemoriranje s TTL-om i invalidacijom verzijom ključa te *graceful fallback* mehanizam pri prekidu rada Redisa.

## Opis arhitekture

Sustav se sastoji od tri servisa orkestrirana putem `docker-compose.yml`:

- **API (`app/main.py` — FastAPI):** Izlaže endpointe `POST /activities`, `GET /health`, `GET /analytics/course-activity`, `GET /analytics/quiz-performance` i `GET /analytics/inactive-students`.
- **Baza podataka (`elearning_mongo` — MongoDB 7.0):** Pohranjuje zapise aktivnosti (uključujući skupove testnih podataka do 500k zapisa) te izvršava agregacije i indeksirane upite.
- **Predmemorija (`elearning_redis` — Redis 7.2-alpine):** Smanjuje latenciju ponavljanih upita (*warm hit*), invalidira zastarjele ključeve nakon `POST /activities` i vraća zaglavlje `X-Cache` (`MISS`, `HIT`, `BYPASS-REDIS-DOWN`).

### Dokumentni model i obrazloženje

Zapisi o aktivnostima studenata pohranjuju se u dokumentnoj kolekciji u MongoDB-u (npr. `student_id`, `course_id`, `activity_type`, `timestamp` i metapodaci specifični za aktivnost). Ugrađivanje (embedding) koristi se za male, fiksne metapodatke povezane uz sam događaj kako bi se agregacijski upiti izvodili u jednom prolazu bez skupih spajanja, dok se identifikatori entiteta (`student_id`, `course_id`) vode kao reference/ključevi kako bi se izbjegla dupliciranja i rast dokumenata.

Struktura repozitorija:

```text
elearning-analytics/
├── app/                  # FastAPI aplikacija i logika pristupa MongoDB/Redis
├── scripts/              # Skripte za generiranje podataka i benchmark testove
├── docs/results/         # Spremljeni rezultati (indexes_report.txt, cache_benchmark.csv)
├── docker-compose.yml    # Definicija servisa, mreža i volumena
└── README.md
```

## Preduvjeti i potrebni resursi

- **Softver:** Git, Docker i Docker Compose v2 (`docker compose`).
- **Mreža i portovi:** Slobodni lokalni portovi za API, MongoDB i Redis (provjeri točne mapirane portove u `docker-compose.yml`).
- **Hardver (orijentacijski):** Dovoljno RAM-a i diska za MongoDB 7.0, Redis i generirani dataset (za veće benchmark setove preporučuje se barem 4 GB slobodnog RAM-a i nekoliko GB prostora na disku).

## Postavljanje konfiguracije

1. Kloniraj repozitorij i uđi u mapu projekta:

   ```bash
   git clone [https://github.com/nikolinabioksic/elearning-analytics.git](https://github.com/nikolinabioksic/elearning-analytics.git)
   cd elearning-analytics
   ```

2. Ako `docker-compose.yml` koristi varijable okruženja (`.env`), pripremi ih prije pokretanja prema predlošku ili zadanim vrijednostima u `docker-compose.yml`. Ne *commitaj* tajne ključeve ni produkcijske lozinke.

## Pokretanje i inicijalizacija

1. Izgradi slike i pokreni servise u pozadini:

   ```bash
   docker compose up -d --build
   ```

2. Provjeri status kontejnera:

   ```bash
   docker compose ps
   ```

3. Potvrdi da je API dostupan:

   ```bash
   curl -i http://localhost:8000/health
   ```

   *(Prilagodi port `8000` ako `docker-compose.yml` mapira drugi port.)*

4. Inicijalizacija podataka i indeksa: pokreni odgovarajuće skripte iz `scripts/` (npr. generator sintetičkih podataka i skriptu za kreiranje indeksa — provjeri točne nazive datoteka u mapi `scripts/`).

## Primjeri korištenja

- **Upis nove aktivnosti (uz invalidaciju predmemorije):**

  ```bash
  curl -X POST http://localhost:8000/activities \
    -H "Content-Type: application/json" \
    -d '{"student_id": "s1", "course_id": "c1", "activity_type": "view"}'
  ```

- **Dohvat analitike aktivnosti po kolegiju (prvi poziv `MISS`, ponovljeni `HIT`):**

  ```bash
  curl -i "http://localhost:8000/analytics/course-activity?course_id=c1"
  ```

- **Rezultati kvizova i neaktivni studenti:**

  ```bash
  curl -s "http://localhost:8000/analytics/quiz-performance"
  curl -s "http://localhost:8000/analytics/inactive-students"
  ```

## Postupak izvođenja testnih scenarija

1. **Benchmark indeksiranja u MongoDB-u:** Pokreni skriptu za mjerenje indeksa iz `scripts/` i usporedi izlaz s `docs/results/indexes_report.txt` (očekivano: smanjenje `totalDocsExamined` za ~5,9× nakon indeksiranja).
2. **Benchmark predmemorije i invalidacije:** Pokreni skriptu za mjerenje predmemorije iz `scripts/` i usporedi s `docs/results/cache_benchmark.csv` (provjera *warm hit*-a i invalidacije nakon `POST /activities`).
3. **Test *graceful fallback*-a pri padu Redisa:**

   ```bash
   docker compose stop redis
   curl -i "http://localhost:8000/analytics/course-activity?course_id=c1"
   docker compose start redis
   ```

   Očekivano: API i dalje odgovara `200 OK` uz zaglavlje `X-Cache: BYPASS-REDIS-DOWN` *(provjeri naziv Redis servisa u `docker-compose.yml` ako se razlikuje od `redis`)*.

## Gašenje sustava

- Zaustavi i ukloni kontejnere i mrežu (zadržava volumene/podatke)
  docker compose down
  ```

- Za potpuno čišćenje uključujući volumene (svježi start od nule):

  ```bash
  docker compose down -v
  ```