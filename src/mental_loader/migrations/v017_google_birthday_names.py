"""Clean Google birthday summaries that were saved as people's names."""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from mental_loader.birthdays import google_birthday_name
from mental_loader.storage import Birthday, OccasionSettings


def repair_names(db):
    birthdays = db.scalars(
        select(Birthday).where(
            Birthday.calendar_id.startswith("google:"), Birthday.calendar_id.endswith(":primary")
        )
    )
    documents = {}
    for birthday in birthdays:
        previous = birthday.recipient
        name = google_birthday_name(previous)
        if name == previous:
            continue
        birthday.recipient = name
        scope = birthday.conversation_id
        if scope not in documents:
            row = db.get(OccasionSettings, scope)
            documents[scope] = (row, json.loads(row.document) if row else {}, False)
        row, doc, _ = documents[scope]
        person = doc.get("people", {}).get(birthday.person_id)
        if person and person["name"] == previous:
            person["name"] = name
            documents[scope] = (row, doc, True)

    for row, doc, changed in documents.values():
        if changed:
            row.document = json.dumps(doc)
            row.revision += 1


def upgrade(connection):
    with Session(connection) as db:
        repair_names(db)
        db.commit()
