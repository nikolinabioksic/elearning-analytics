# E-Learning Analytics (FastAPI + MongoDB + Redis)

Kontejnerizirani sustav za analitiku e-learning aktivnosti s MongoDB-om (agregacije i složeni indeksi), Redisom (cache-aside, TTL i invalidacija verzijom ključa) te *graceful fallback* mehanizmom pri prekidu rada Redisa.

## Servisi
- **API:** FastAPI (`app/main.py`) — `POST /activities`, `GET /health`, `GET /analytics/course-activity`, `GET /analytics/quiz-performance`, `GET /analytics/inactive-students`
- **Baza:** MongoDB 7.0 (`elearning_mongo`)
- **Predmemorija:** Redis 7.2-alpine (`elearning_redis`), zaglavlje `X-Cache` (`MISS`, `HIT`, `BYPASS-REDIS-DOWN`)

## Pokretanje
```bash
docker compose up -d --build
docker compose ps