import json
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Response
from pydantic import BaseModel, Field
from pymongo import MongoClient
from pymongo.errors import PyMongoError
import redis

MONGO_URI = os.getenv("MONGO_URI", "mongodb://mongo:27017")
MONGO_DB = os.getenv("MONGO_DB", "elearning_analytics")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
CACHE_TTL_SEC = int(os.getenv("CACHE_TTL_SEC", "120"))

mongo_client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
db = mongo_client[MONGO_DB]

redis_client = redis.Redis(
    host=REDIS_HOST,
    port=REDIS_PORT,
    decode_responses=True,
    socket_connect_timeout=0.3,
    socket_timeout=0.3,
)

app = FastAPI(title="E-Learning Analytics API", version="0.2.0")


class QuizPayload(BaseModel):
    quizId: str
    score: float = Field(ge=0)
    maxScore: float = Field(gt=0)


class AssignmentPayload(BaseModel):
    assignmentId: str
    submittedLate: bool = False


class ActivityIn(BaseModel):
    userId: str
    courseId: str
    type: Literal["material_open", "quiz_attempt", "assignment_submit"]
    timestamp: Optional[datetime] = None
    durationSec: int = Field(default=0, ge=0)
    quiz: Optional[QuizPayload] = None
    assignment: Optional[AssignmentPayload] = None


def get_version(key: str) -> tuple[str, bool]:
    """Vraća (verzija, redis_dostupan)."""
    try:
        val = redis_client.get(key)
        return (val if val is not None else "0"), True
    except redis.RedisError:
        return "no-redis", False


def mark_dirty_in_mongo(course_id: str) -> None:
    """Bilježi da je došlo do upisa dok Redis nije bio dostupan."""
    try:
        now = datetime.now(timezone.utc)
        db.cache_dirty.update_one(
            {"_id": f"course:{course_id}"},
            {"$set": {"dirty": True, "updatedAt": now}},
            upsert=True,
        )
        db.cache_dirty.update_one(
            {"_id": "global:activities"},
            {"$set": {"dirty": True, "updatedAt": now}},
            upsert=True,
        )
    except PyMongoError:
        pass


def get_synced_version(version_key: str, dirty_doc_id: str) -> tuple[str, bool]:
    """Vraća (verzija, redis_dostupan); nakon oporavka Redisa inkrementira dirty verzije."""
    ver, redis_up = get_version(version_key)
    if not redis_up:
        return ver, False

    try:
        dirty_doc = db.cache_dirty.find_one({"_id": dirty_doc_id, "dirty": True})
        if dirty_doc:
            new_ver = str(redis_client.incr(version_key))
            db.cache_dirty.update_one(
                {"_id": dirty_doc_id},
                {"$set": {"dirty": False, "syncedAt": datetime.now(timezone.utc)}},
            )
            return new_ver, True
    except (PyMongoError, redis.RedisError):
        pass

    return ver, True


def cache_get(key: str) -> tuple[Optional[Any], str]:
    """Čita iz Redisa; vraća (podaci, status)."""
    try:
        raw = redis_client.get(key)
        if raw is None:
            return None, "MISS"
        return json.loads(raw), "HIT"
    except redis.RedisError:
        return None, "BYPASS-REDIS-DOWN"


def cache_set(key: str, payload: Any, ttl: int = CACHE_TTL_SEC) -> None:
    try:
        redis_client.setex(key, ttl, json.dumps(payload, default=str))
    except redis.RedisError:
        pass


def invalidate_on_write(course_id: str) -> str:
    """Invalidira verziju kolegija i globalnu verziju za neaktivne studente."""
    try:
        pipe = redis_client.pipeline()
        pipe.incr(f"course_ver:{course_id}")
        pipe.incr("activities_ver")
        pipe.execute()
        return "invalidated"
    except redis.RedisError:
        mark_dirty_in_mongo(course_id)
        return "bypassed-redis-down"


@app.get("/health")
def health():
    mongo_ok = False
    redis_ok = False

    try:
        mongo_client.admin.command("ping")
        mongo_ok = True
    except PyMongoError:
        mongo_ok = False

    try:
        redis_ok = bool(redis_client.ping())
    except redis.RedisError:
        redis_ok = False

    return {
        "status": "ok" if mongo_ok else "degraded",
        "mongo": mongo_ok,
        "redis": redis_ok,
    }


@app.post("/activities", status_code=201)
def create_activity(activity: ActivityIn):
    doc = activity.model_dump()
    doc["timestamp"] = activity.timestamp or datetime.now(timezone.utc)

    try:
        result = db.activities.insert_one(doc)
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail=f"MongoDB error: {exc}") from exc

    cache_status = invalidate_on_write(activity.courseId)

    return {
        "id": str(result.inserted_id),
        "courseId": activity.courseId,
        "type": activity.type,
        "cache": cache_status,
    }


@app.get("/analytics/course-activity")
def course_activity(
    response: Response,
    course_id: str = Query(..., min_length=1),
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    bypass_cache: bool = False,
):
    ver, redis_up = get_synced_version(f"course_ver:{course_id}", f"course:{course_id}")
    cache_key = (
        f"analytics:course_activity:{course_id}:v{ver}:"
        f"{date_from.isoformat() if date_from else 'min'}:{date_to.isoformat() if date_to else 'max'}"
    )

    if not bypass_cache and redis_up:
        cached, status = cache_get(cache_key)
        if cached is not None:
            response.headers["X-Cache"] = status
            return cached

    match_stage: dict[str, Any] = {"courseId": course_id}
    if date_from or date_to:
        ts_filter: dict[str, Any] = {}
        if date_from:
            ts_filter["$gte"] = date_from
        if date_to:
            ts_filter["$lte"] = date_to
        match_stage["timestamp"] = ts_filter

    pipeline = [
        {"$match": match_stage},
        {
            "$group": {
                "_id": {
                    "year": {"$year": "$timestamp"},
                    "month": {"$month": "$timestamp"},
                    "day": {"$dayOfMonth": "$timestamp"},
                },
                "totalEvents": {"$sum": 1},
                "totalDurationSec": {"$sum": "$durationSec"},
                "uniqueUsersSet": {"$addToSet": "$userId"},
            }
        },
        {
            "$project": {
                "_id": 0,
                "date": {
                    "$dateFromParts": {
                        "year": "$_id.year",
                        "month": "$_id.month",
                        "day": "$_id.day",
                    }
                },
                "totalEvents": 1,
                "totalDurationSec": 1,
                "uniqueUsers": {"$size": "$uniqueUsersSet"},
            }
        },
        {"$sort": {"date": 1}},
    ]

    try:
        rows = list(db.activities.aggregate(pipeline))
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail=f"MongoDB error: {exc}") from exc

    payload = {
        "courseId": course_id,
        "ttlSec": CACHE_TTL_SEC,
        "buckets": rows,
    }

    if not bypass_cache:
        if redis_up:
            cache_set(cache_key, payload)
            response.headers["X-Cache"] = "MISS"
        else:
            response.headers["X-Cache"] = "BYPASS-REDIS-DOWN"
    else:
        response.headers["X-Cache"] = "BYPASS-REQUEST"

    return payload


@app.get("/analytics/quiz-performance")
def quiz_performance(
    response: Response,
    course_id: str = Query(..., min_length=1),
    bypass_cache: bool = False,
):
    ver, redis_up = get_synced_version(f"course_ver:{course_id}", f"course:{course_id}")
    cache_key = f"analytics:quiz_perf:{course_id}:v{ver}"

    if not bypass_cache and redis_up:
        cached, status = cache_get(cache_key)
        if cached is not None:
            response.headers["X-Cache"] = status
            return cached

    pipeline = [
        {
            "$match": {
                "courseId": course_id,
                "type": "quiz_attempt",
                "quiz.maxScore": {"$gt": 0},
            }
        },
        {
            "$project": {
                "quizId": "$quiz.quizId",
                "pct": {
                    "$multiply": [
                        {"$divide": ["$quiz.score", "$quiz.maxScore"]},
                        100,
                    ]
                },
            }
        },
        {
            "$group": {
                "_id": "$quizId",
                "attempts": {"$sum": 1},
                "avgPct": {"$avg": "$pct"},
                "minPct": {"$min": "$pct"},
                "maxPct": {"$max": "$pct"},
            }
        },
        {
            "$project": {
                "_id": 0,
                "quizId": "$_id",
                "attempts": 1,
                "avgPct": {"$round": ["$avgPct", 2]},
                "minPct": {"$round": ["$minPct", 2]},
                "maxPct": {"$round": ["$maxPct", 2]},
            }
        },
        {"$sort": {"quizId": 1}},
    ]

    try:
        rows = list(db.activities.aggregate(pipeline))
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail=f"MongoDB error: {exc}") from exc

    payload = {
        "courseId": course_id,
        "ttlSec": CACHE_TTL_SEC,
        "quizzes": rows,
    }

    if not bypass_cache:
        if redis_up:
            cache_set(cache_key, payload)
            response.headers["X-Cache"] = "MISS"
        else:
            response.headers["X-Cache"] = "BYPASS-REDIS-DOWN"
    else:
        response.headers["X-Cache"] = "BYPASS-REQUEST"

    return payload


@app.get("/analytics/inactive-students")
def inactive_students(
    response: Response,
    days: int = Query(default=14, ge=1, le=365),
    bypass_cache: bool = False,
):
    ver, redis_up = get_synced_version("activities_ver", "global:activities")
    cache_key = f"analytics:inactive_students:days{days}:v{ver}"

    if not bypass_cache and redis_up:
        cached, status = cache_get(cache_key)
        if cached is not None:
            response.headers["X-Cache"] = status
            return cached

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)

    pipeline = [
        {
            "$group": {
                "_id": "$userId",
                "lastActivity": {"$max": "$timestamp"},
                "totalActivities": {"$sum": 1},
            }
        },
        {"$match": {"lastActivity": {"$lt": cutoff}}},
        {
            "$project": {
                "_id": 0,
                "userId": "$_id",
                "lastActivity": 1,
                "totalActivities": 1,
            }
        },
        {"$sort": {"lastActivity": 1}},
    ]

    try:
        rows = list(db.activities.aggregate(pipeline))
    except PyMongoError as exc:
        raise HTTPException(status_code=503, detail=f"MongoDB error: {exc}") from exc

    payload = {
        "inactiveThresholdDays": days,
        "cutoffUtc": cutoff.isoformat(),
        "ttlSec": CACHE_TTL_SEC,
        "students": rows,
    }

    if not bypass_cache:
        if redis_up:
            cache_set(cache_key, payload)
            response.headers["X-Cache"] = "MISS"
        else:
            response.headers["X-Cache"] = "BYPASS-REDIS-DOWN"
    else:
        response.headers["X-Cache"] = "BYPASS-REQUEST"

    return payload