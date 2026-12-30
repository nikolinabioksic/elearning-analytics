# E-Learning Analytics (FastAPI + MongoDB + Redis)

Kontejnerizirani sustav za analitiku e-learning aktivnosti izgrađen s **FastAPI**, **MongoDB 7.0** i **Redis 7.2-alpine**. Sustav podržava agregacijske upite, složene indekse, *cache-aside* predmemoriranje s TTL-om i invalidacijom verzijom ključa, sinkronizaciju *dirty* stanja nakon pada Redisa te *graceful fallback* mehanizam pri prekidu rada Redisa.

## Opis arhitekture

Sustav se sastoji od tri servisa orkestrirana putem `docker-compose.yml`:

- **API (`app/main.py` — FastAPI):** Izlaže endpointe `POST /activities`, `GET /health`, `GET /analytics/course-activity`, `GET /analytics/quiz-performance` i `GET /analytics/inactive-students`.
- **Baza podataka (`elearning_mongo` — MongoDB 7.0):** Pohranjuje zapise aktivnosti u kolekciji `activities` (uključujući skupove testnih podataka do 500k zapisa), vodi `cache_dirty` zapise za oporavak Redisa te izvršava agregacije i indeksirane upite.
- **Predmemorija (`elearning_redis` — Redis 7.2-alpine):** Smanjuje latenciju ponavljanih upita (*warm hit*), invalidira zastarjele ključeve nakon `POST /activities` i vraća zaglavlje `X-Cache` (`MISS`, `HIT`, `BYPASS-REDIS-DOWN`, `BYPASS-REQUEST`).

### Dokumentni model i obrazloženje

Zapisi o aktivnostima studenata pohranjuju se u kolekciji `activities` u MongoDB-u s poljima `userId`, `courseId`, `type` (`material_open`, `quiz_attempt`, `assignment_submit`), `timestamp`, `durationSec` te ugrađenim objektima `quiz` i `assignment`. Ugrađivanje (embedding) koristi se za male, fiksne metapodatke povezane uz sam događaj kako bi se agregacijski upiti izvodili u jednom prolazu bez skupih spajanja, dok se identifikatori entiteta (`userId`, `courseId`) vode kao reference/ključevi kako bi se izbjeglo dupliciranje i nekontrolirani rast dokumenata.

Struktura repozitorija:

```text
elearning-analytics/
├── app/                  # FastAPI aplikacija i logika pristupa MongoDB/Redis
├── scripts/              # generate_data.py, benchmark_indexes.py, benchmark_cache.py
├── docs/results/         # Spremljeni rezultati (indexes_report.txt, cache_benchmark.csv)
├── docker-compose.yml    # Definicija servisa, mreža i volumena
└── README.md