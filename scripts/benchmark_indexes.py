import os
from datetime import datetime, timedelta, timezone
from pymongo import ASCENDING, DESCENDING, MongoClient

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "elearning_analytics")


def extract_stats(explain_doc: dict) -> dict:
    if "executionStats" in explain_doc:
        es = explain_doc["executionStats"]
        return {
            "time_ms": es.get("executionTimeMillis"),
            "docs": es.get("totalDocsExamined"),
            "keys": es.get("totalKeysExamined"),
            "returned": es.get("nReturned"),
        }

    for st in explain_doc.get("stages", []):
        es = st.get("$cursor", {}).get("executionStats")
        if es:
            return {
                "time_ms": es.get("executionTimeMillis"),
                "docs": es.get("totalDocsExamined"),
                "keys": es.get("totalKeysExamined"),
                "returned": es.get("nReturned"),
            }

    return {"time_ms": None, "docs": None, "keys": None, "returned": None}


def run_explain(db, label: str):
    col = db["activities"]
    cutoff = datetime.now(timezone.utc) - timedelta(days=14)

    pipelines = {
        "course_activity": [
            {"$match": {"courseId": "CS101", "timestamp": {"$gte": cutoff}}},
            {"$group": {"_id": "$userId", "count": {"$sum": 1}}},
        ],
        "quiz_performance": [
            {"$match": {"courseId": "CS101", "type": "quiz_attempt"}},
            {"$group": {"_id": "$quiz.quizId", "avgScore": {"$avg": "$quiz.score"}}},
        ],
        "inactive_students": [
            {"$group": {"_id": "$userId", "lastActivity": {"$max": "$timestamp"}}},
            {"$match": {"lastActivity": {"$lt": cutoff}}},
        ],
    }

    print(f"\n=== {label} ===")
    for name, pipeline in pipelines.items():
        res = db.command(
            "aggregate",
            "activities",
            pipeline=pipeline,
            explain=True,
            comment=f"bench_{name}",
        )
        stats = extract_stats(res)

        if stats["docs"] is None and name == "course_activity":
            exp = db.command(
                "explain",
                {
                    "find": "activities",
                    "filter": {"courseId": "CS101", "timestamp": {"$gte": cutoff}},
                },
                verbosity="executionStats",
            )
            es = exp.get("executionStats", {})
            stats = {
                "time_ms": es.get("executionTimeMillis"),
                "docs": es.get("totalDocsExamined"),
                "keys": es.get("totalKeysExamined"),
                "returned": es.get("nReturned"),
            }

        print(
            f"{name}: "
            f"executionTimeMillis={stats['time_ms']} | "
            f"totalDocsExamined={stats['docs']} | "
            f"totalKeysExamined={stats['keys']} | "
            f"nReturned={stats['returned']}"
        )


def main():
    client = MongoClient(MONGO_URI)
    db = client[MONGO_DB]
    col = db["activities"]

    print(f"Ukupno dokumenata u 'activities': {col.count_documents({})}")

    for idx_name in list(col.index_information().keys()):
        if idx_name != "_id_":
            col.drop_index(idx_name)

    run_explain(db, "PRIJE INDEKSIRANJA")

    col.create_index([("courseId", ASCENDING), ("timestamp", DESCENDING)], name="idx_course_ts")
    col.create_index(
        [("type", ASCENDING), ("courseId", ASCENDING), ("timestamp", DESCENDING)],
        name="idx_type_course_ts",
    )
    col.create_index([("userId", ASCENDING), ("timestamp", DESCENDING)], name="idx_user_ts")

    run_explain(db, "NAKON INDEKSIRANJA")


if __name__ == "__main__":
    main()