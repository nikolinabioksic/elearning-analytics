import argparse
import os
from datetime import datetime, timedelta, timezone
from pymongo import ASCENDING, DESCENDING, MongoClient

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB = os.getenv("MONGO_DB", "elearning_analytics")


def _find_winning_stages(node: dict | list | None, found: list[str]) -> None:
    if isinstance(node, list):
        for item in node:
            _find_winning_stages(item, found)
    elif isinstance(node, dict):
        stage = node.get("stage")
        if stage:
            found.append(stage)
        for key in ("inputStage", "inputStages", "shards", "executionStages"):
            if key in node:
                _find_winning_stages(node[key], found)


def extract_stats(explain_doc: dict) -> dict:
    stages_found: list[str] = []

    if "executionStats" in explain_doc:
        es = explain_doc["executionStats"]
        _find_winning_stages(es.get("executionStages"), stages_found)
        return {
            "time_ms": es.get("executionTimeMillis"),
            "docs": es.get("totalDocsExamined"),
            "keys": es.get("totalKeysExamined"),
            "returned": es.get("nReturned"),
            "stages": "->".join(dict.fromkeys(stages_found)) or "N/A",
        }

    for st in explain_doc.get("stages", []):
        cursor = st.get("$cursor")
        if isinstance(cursor, dict):
            es = cursor.get("executionStats")
            if es:
                _find_winning_stages(es.get("executionStages"), stages_found)
                return {
                    "time_ms": es.get("executionTimeMillis"),
                    "docs": es.get("totalDocsExamined"),
                    "keys": es.get("totalKeysExamined"),
                    "returned": es.get("nReturned"),
                    "stages": "->".join(dict.fromkeys(stages_found)) or "N/A",
                }

    # Fallback za sharded/novije strukture
    if "stages" in explain_doc and explain_doc["stages"]:
        return {
            "time_ms": explain_doc.get("executionTimeMillis"),
            "docs": explain_doc.get("totalDocsExamined"),
            "keys": explain_doc.get("totalKeysExamined"),
            "returned": explain_doc.get("nReturned"),
            "stages": "AGG_STAGES_ONLY",
        }

    return {"time_ms": None, "docs": None, "keys": None, "returned": None, "stages": "N/A"}


def explain_pipeline(db, pipeline: list[dict], comment: str) -> dict:
    # Pokušaj 1: db.command("explain", ...) s verbosity="executionStats"
    try:
        res = db.command(
            "explain",
            {
                "aggregate": "activities",
                "pipeline": pipeline,
                "cursor": {},
                "comment": comment,
            },
            verbosity="executionStats",
        )
        stats = extract_stats(res)
        if stats["docs"] is not None or stats["time_ms"] is not None:
            return stats
    except Exception:
        pass

    # Pokušaj 2: aggregate s explain=True i options
    res = db.command(
        "aggregate",
        "activities",
        pipeline=pipeline,
        explain=True,
        comment=comment,
    )
    return extract_stats(res)


def run_explain(db, label: str, lines: list[str]) -> None:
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

    header = f"\n=== {label} ==="
    print(header)
    lines.append(header)

    for name, pipeline in pipelines.items():
        stats = explain_pipeline(db, pipeline, f"bench_{name}")
        line = (
            f"{name}: "
            f"executionTimeMillis={stats['time_ms']} | "
            f"totalDocsExamined={stats['docs']} | "
            f"totalKeysExamined={stats['keys']} | "
            f"nReturned={stats['returned']} | "
            f"plan={stats['stages']}"
        )
        print(line)
        lines.append(line)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output",
        default="docs/results/indexes_report.txt",
        help="Putanja za spremanje izvještaja",
    )
    args = parser.parse_args()

    client = MongoClient(MONGO_URI)
    db = client[MONGO_DB]
    col = db["activities"]

    lines: list[str] = []
    count_line = f"Ukupno dokumenata u 'activities': {col.count_documents({})}"
    print(count_line)
    lines.append(count_line)

    for idx_name in list(col.index_information().keys()):
        if idx_name != "_id_":
            col.drop_index(idx_name)

    run_explain(db, "PRIJE INDEKSIRANJA", lines)

    col.create_index([("courseId", ASCENDING), ("timestamp", DESCENDING)], name="idx_course_ts")
    col.create_index(
        [("type", ASCENDING), ("courseId", ASCENDING), ("timestamp", DESCENDING)],
        name="idx_type_course_ts",
    )
    col.create_index([("userId", ASCENDING), ("timestamp", DESCENDING)], name="idx_user_ts")

    run_explain(db, "NAKON INDEKSIRANJA", lines)

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write("\n".join(lines).lstrip() + "\n")
    print(f"\nIzvještaj spremljen u: {args.output}")


if __name__ == "__main__":
    main()