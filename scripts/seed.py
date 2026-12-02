"""Load the demo data into an empty database: python -m scripts.seed

Meant for the deployed demo, where the database starts empty. It runs only when
SEED_DEMO_DATA=1, it adds nothing to a database that already has a topic, and it
never deletes or changes anything.

Topics 1-6 are the invented stage-5 scenarios, read from their _updates.md files
only. Topics 2-6 also get a saved analysis, taken from one real run of the final
round (scripts/topicN/eval/); topic 1 has none, so that "analyse" can be shown live.
No expected (answer key) file is read. All dates are moved by one shift, so the
distances between them stay as in the scenarios while the urgency levels do not go
stale. Dates written inside the texts are not changed. Some topics get a milestone
(MILESTONES), and one extra topic is closed with a due date that has passed.
"""

import json
import os
import sys
from datetime import timedelta

from dotenv import load_dotenv

from app.core.deadlines import CLOSED, today_in_israel
from app.storage.db import DEFAULT_DATABASE_URL, get_engine
from app.storage.repository import add_analysis, add_topic, add_update, get_topic, list_topics, set_topic_status
from scripts.eval_topics import DEFAULT_TODAY, ROOT, load_topic

ENABLE_VARIABLE = "SEED_DEMO_DATA"

SCENARIO_NAMES = ("topic1", "topic2", "topic3", "topic4", "topic5", "topic6")
# Topic 1 stays without an analysis, for a live demonstration of the button
ANALYSED_NAMES = SCENARIO_NAMES[1:]
FINAL_STAMP = "20261118-085516"  # the first stamp of the reported round (scripts/EVAL_RUNS.md)

# (title, required outcome, days from today): the levels the scenarios do not reach
EXTRA_TOPICS = (
    (
        "טקסט הקיר והלייבלים",
        "קובץ סופי של טקסט הקיר ושל הלייבלים, אחרי עריכה, תרגום, עימוד והגהה, נמצא אצל מפיק הגרפיקה.",
        0,
    ),
    (
        "הזמנה לפתיחה",
        "ההזמנה לפתיחה מוכנה לשליחה: אחרי עריכה ותרגום, ואושרה על ידי העורכת, המתרגמת, האוצרת, "
        "הפקת המוסד המציג והספונסרים.",
        1,
    ),
    (
        "ביטוח העבודות",
        "אישור כיסוי ביטוחי בכתב לכל העבודות המושאלות, מקיר לקיר: הובלה לתערוכה, תקופת התצוגה והחזרה.",
        3,
    ),
)

# A closed topic whose due date has passed: it shows that a closed topic is never overdue
CLOSED_TOPIC = (
    "מודעה לפתיחה בעיתון",
    "המודעה לפתיחה אושרה על ידי האוצרת ונשלחה לעיתון לפני סגירת הגיליון.",
    -5,
)

# What depends on a topic (the milestone field), for some of the scenarios only.
# Kept here and not in the scenario files, which stay as they were in stage 5.
MILESTONES = {
    "topic1": "הגשת הקטלוג לדפוס",
    "topic3": "תליית העבודות באולם",
    "topic4": "השקת הקטלוג בערב הפתיחה",
}


def scenario_title(name):
    """The first line of the scenario file, without its "topic N:" prefix."""
    path = ROOT / "scripts" / name / f"{name}_updates.md"
    first_line = path.read_text(encoding="utf-8").split("\n", 1)[0]
    return first_line.split(":", 1)[1].strip()


def insert_topic(engine, topic, title, shift):
    """Insert a parsed scenario topic with its dates moved by `shift`.

    Returns (topic id, {update number in the file: update id in the database}).
    """
    topic_id = add_topic(engine, title, topic.deadline + shift, topic.required_outcome, MILESTONES.get(topic.name, ""))
    update_ids = {
        update.id: add_update(engine, topic_id, update.kind, update.content, update.entry_date + shift)
        for update in topic.updates
    }
    return topic_id, update_ids


class SampleError(ValueError):
    """The run file cannot be loaded with this topic."""


def _referenced_ids(result):
    """Every update number that the saved analysis points at."""
    findings = [f for row in result["items"] for f in row["findings"]]
    ids = {f["update_id"] for f in findings}
    ids.update(i for f in findings for i in f["also_in_earlier"])
    ids.update(w["update_id"] for w in result["injection_warnings"])
    ids.update(w["update_id"] for w in result["direction_warnings"])
    ids.update(pair[0] for pair in result["not_read"])
    return ids


def read_sample(name, stamp, run):
    """Returns (topic, title, result), checked. Writes nothing."""
    topic = load_topic(name)
    path = ROOT / "scripts" / name / "eval" / f"{name}_run{run}_{stamp}.json"
    if not path.is_file():
        raise SampleError(f"{name}: {path} does not exist")
    saved = json.loads(path.read_text(encoding="utf-8"))
    if not saved.get("ok"):
        raise SampleError(f"{name}: {path.name} is a failed run")
    unknown = _referenced_ids(saved["result"]) - {u.id for u in topic.updates}
    if unknown:
        raise SampleError(f"{name}: {path.name} points at updates that are not in the topic: {sorted(unknown)}")
    return topic, scenario_title(name), saved["result"]


def _remap(result, ids):
    """The result with the file's update numbers replaced by database ids.

    The dates inside not_read and direction_warnings stay as saved; the screen takes
    dates from the stored updates.
    """
    return {
        **result,
        "items": [
            {
                **row,
                "findings": [
                    {**f, "update_id": ids[f["update_id"]], "also_in_earlier": [ids[i] for i in f["also_in_earlier"]]}
                    for f in row["findings"]
                ],
            }
            for row in result["items"]
        ],
        "injection_warnings": [{**w, "update_id": ids[w["update_id"]]} for w in result["injection_warnings"]],
        "direction_warnings": [{**w, "update_id": ids[w["update_id"]]} for w in result["direction_warnings"]],
        "not_read": [[ids[number], entry_date] for number, entry_date in result["not_read"]],
    }


def load_sample(engine, sample, today):
    """Insert one checked sample from read_sample, with its analysis. Returns the topic id.

    The analysis keeps the topic's moved due date and the database ids of its updates,
    so that it is not shown as an old analysis.
    """
    topic, title, result = sample
    topic_id, ids = insert_topic(engine, topic, title, today - DEFAULT_TODAY)
    stored = get_topic(engine, topic_id)
    result = _remap(result, ids)
    meta = result.pop("meta")
    our_side = ", ".join(topic.our_side)
    add_analysis(engine, topic_id, result, meta, our_side, ids.values(), stored["required_outcome"], stored["due_date"])
    return topic_id


def seed(engine, today):
    """Returns False, without writing anything, if the database already has a topic."""
    if list_topics(engine):
        return False
    # Read and check every file before the first write, so a broken file leaves the database empty
    samples = [read_sample(name, FINAL_STAMP, 1) for name in ANALYSED_NAMES]
    plain = [(load_topic(SCENARIO_NAMES[0]), scenario_title(SCENARIO_NAMES[0]))]
    for topic, title in plain:
        insert_topic(engine, topic, title, today - DEFAULT_TODAY)
    for sample in samples:
        load_sample(engine, sample, today)
    for title, required_outcome, days in EXTRA_TOPICS:
        add_topic(engine, title, today + timedelta(days=days), required_outcome)
    title, required_outcome, days = CLOSED_TOPIC
    set_topic_status(engine, add_topic(engine, title, today + timedelta(days=days), required_outcome), CLOSED)
    return True


def main():
    load_dotenv()  # the same DATABASE_URL the app would use
    # Checked before the database is opened: opening it already creates files and tables
    if os.environ.get(ENABLE_VARIABLE) != "1":
        print(f"{ENABLE_VARIABLE}=1 is not set, nothing was loaded.", file=sys.stderr)
        return 1
    engine = get_engine(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL))
    if seed(engine, today_in_israel()):
        print("Demo data loaded.")
    else:
        print("The database already has topics, nothing was loaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
