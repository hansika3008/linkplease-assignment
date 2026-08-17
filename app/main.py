import hashlib
import hmac
import time

from fastapi import BackgroundTasks, Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.database import Base, SessionLocal, engine, ensure_indexes
from app.dm_service import PSEUDOGRAM_API_KEY, get_dm_status, send_dm
from app.schemas import RuleCreate, WebhookEvent

Base.metadata.create_all(bind=engine)
ensure_indexes()

app = FastAPI(title="LinkPlease Assignment API")


# ---------- Database helpers ----------


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def is_comment_deleted(db: Session, comment_id: str | None) -> bool:
    if not comment_id:
        return False
    return (
        db.query(models.DeletedComment)
        .filter(models.DeletedComment.comment_id == comment_id)
        .first()
        is not None
    )


def record_duplicate(db: Session, event_id: str, count: int = 1):
    for _ in range(max(0, count)):
        db.add(models.DuplicateEvent(event_id=event_id))
    db.commit()


def matching_rule_count(db: Session, text: str | None) -> int:
    if not text:
        return 0
    comment_text = text.casefold()
    return sum(
        1
        for rule in db.query(models.Rule).all()
        if rule.keyword.casefold() in comment_text
    )


# ---------- DM worker ----------


def process_dm_job(job_id: int):
    """Send a queued DM, reconcile delivery, and retry delivery failures."""
    db = SessionLocal()

    try:
        job = db.query(models.DMJob).filter(models.DMJob.id == job_id).first()
        if not job:
            return

        if job.status in {"delivered", "failed", "cancelled"}:
            return

        # A deletion can arrive after the job was queued but before the worker runs.
        if is_comment_deleted(db, job.comment_id):
            job.status = "cancelled"
            db.commit()
            return

        max_delivery_attempts = 3

        while job.attempts < max_delivery_attempts:
            if is_comment_deleted(db, job.comment_id):
                job.status = "cancelled"
                db.commit()
                return

            # Same idempotency key is reused for transport retries inside send_dm().
            # A new key is used only after an accepted DM is confirmed failed.
            idempotency_key = (
                f"rule-{job.rule_id}-user-{job.user_id}-attempt-{job.attempts + 1}"
            )

            response = send_dm(
                recipient_user_id=job.user_id,
                message=job.message,
                comment_id=job.comment_id,
                idempotency_key=idempotency_key,
            )

            job.attempts += 1

            if response is None:
                job.status = "failed"
                db.commit()
                return

            if response.status_code not in (200, 202):
                # send_dm has already retried 500/429. A final non-success response
                # is treated as a permanent failure for this delivery attempt.
                job.status = "failed"
                db.commit()
                return

            try:
                response_data = response.json()
            except ValueError:
                job.status = "failed"
                db.commit()
                return

            job.dm_id = response_data.get("dm_id")
            job.status = "queued"
            db.commit()

            if not job.dm_id:
                job.status = "failed"
                db.commit()
                return

            delivered = False
            delivery_failed = False

            # Accepted DMs can remain queued briefly. Reads do not consume the send
            # rate limit, so polling is safe.
            for _ in range(6):
                if is_comment_deleted(db, job.comment_id):
                    # Do not send a replacement after a deletion. The accepted DM
                    # may still deliver; we simply stop retrying this comment.
                    job.status = "cancelled"
                    db.commit()
                    return

                time.sleep(2)

                status_response = get_dm_status(job.dm_id)
                if status_response.status_code != 200:
                    continue

                try:
                    dm_status = status_response.json().get("status")
                except ValueError:
                    dm_status = None

                if dm_status == "delivered":
                    delivered = True
                    break

                if dm_status == "failed":
                    delivery_failed = True
                    break

            if delivered:
                job.status = "delivered"
                db.commit()
                return

            if delivery_failed:
                # Retry with a new idempotency key because the previous DM is
                # explicitly confirmed failed.
                job.status = "queued"
                db.commit()
                continue

            # Still queued after reconciliation window. Leave it queued rather than
            # falsely reporting failure; a later reconciliation can inspect it.
            job.status = "queued"
            db.commit()
            return

        job.status = "failed"
        db.commit()

    except Exception:
        db.rollback()
        try:
            job = db.query(models.DMJob).filter(models.DMJob.id == job_id).first()
            if job and job.status not in {"delivered", "cancelled"}:
                job.status = "failed"
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


# ---------- Routes ----------


@app.get("/")
def home():
    return {"message": "LinkPlease assignment API is running"}


@app.post("/rules", status_code=status.HTTP_201_CREATED)
def create_rule(rule: RuleCreate, db: Session = Depends(get_db)):
    new_rule = models.Rule(keyword=rule.keyword, dm_message=rule.dm_message)
    db.add(new_rule)
    db.commit()
    db.refresh(new_rule)

    return {
        "rule_id": str(new_rule.id),
        "keyword": new_rule.keyword,
        "dm_message": new_rule.dm_message,
    }


@app.post("/webhook")
async def receive_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    # Signature verification MUST use the exact raw bytes received from the sender.
    raw_body = await request.body()
    signature = request.headers.get("X-PseudoGram-Signature")

    if not PSEUDOGRAM_API_KEY:
        return JSONResponse(
            status_code=500,
            content={"detail": "PSEUDOGRAM_API_KEY is not configured"},
        )

    if not signature or not signature.startswith("sha256="):
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid webhook signature"},
        )

    expected = hmac.new(
        PSEUDOGRAM_API_KEY.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()

    provided = signature.split("=", 1)[1].strip()

    if not hmac.compare_digest(expected, provided):
        return JSONResponse(
            status_code=401,
            content={"detail": "Invalid webhook signature"},
        )

    try:
        event = WebhookEvent.model_validate_json(raw_body)
    except Exception:
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid webhook JSON"},
        )

    # Idempotency is based on event_id, not username or text.
    existing_event = (
        db.query(models.Event)
        .filter(models.Event.event_id == event.event_id)
        .first()
    )

    if existing_event:
        blocked = matching_rule_count(db, existing_event.text)
        record_duplicate(db, event.event_id, blocked or 1)
        return {"status": "duplicate"}

    comment = event.data

    # Insert the event first. The unique event_id constraint protects us from
    # concurrent delivery of the same event.
    new_event = models.Event(
        event_id=event.event_id,
        event_type=event.event_type,
        comment_id=comment.comment_id,
        user_id=comment.from_user.user_id if comment.from_user else None,
        text=comment.text,
        processed="pending",
    )

    db.add(new_event)
    try:
        db.commit()
        db.refresh(new_event)
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(models.Event)
            .filter(models.Event.event_id == event.event_id)
            .first()
        )
        blocked = matching_rule_count(db, existing.text if existing else comment.text)
        record_duplicate(db, event.event_id, blocked or 1)
        return {"status": "duplicate"}

    # comment.deleted can arrive before or after comment.created.
    if event.event_type == "comment.deleted":
        if comment.comment_id:
            deleted = (
                db.query(models.DeletedComment)
                .filter(models.DeletedComment.comment_id == comment.comment_id)
                .first()
            )

            if not deleted:
                db.add(models.DeletedComment(comment_id=comment.comment_id))
                db.commit()

            # Cancel jobs that have not reached the external API yet.
            pending_jobs = (
                db.query(models.DMJob)
                .filter(
                    models.DMJob.comment_id == comment.comment_id,
                    models.DMJob.status == "queued",
                )
                .all()
            )

            for job in pending_jobs:
                job.status = "cancelled"
            db.commit()

        new_event.processed = "done"
        db.commit()
        return {"status": "received", "jobs_created": 0}

    if event.event_type != "comment.created":
        new_event.processed = "done"
        db.commit()
        return {"status": "ignored"}

    jobs_created = 0

    if comment.text and comment.from_user and comment.comment_id:
        if is_comment_deleted(db, comment.comment_id):
            new_event.processed = "done"
            db.commit()
            return {"status": "received", "jobs_created": 0}

        comment_text = comment.text.casefold()
        user_id = comment.from_user.user_id
        rules = db.query(models.Rule).all()

        for rule in rules:
            if rule.keyword.casefold() not in comment_text:
                continue

            existing_job = (
                db.query(models.DMJob)
                .filter(
                    models.DMJob.rule_id == rule.id,
                    models.DMJob.user_id == user_id,
                )
                .first()
            )

            if existing_job:
                record_duplicate(db, event.event_id)
                continue

            job = models.DMJob(
                rule_id=rule.id,
                user_id=user_id,
                comment_id=comment.comment_id,
                message=rule.dm_message,
                status="queued",
                attempts=0,
            )

            db.add(job)
            try:
                db.commit()
                db.refresh(job)
            except IntegrityError:
                # Concurrent webhook won the unique (rule_id, user_id) race.
                db.rollback()
                record_duplicate(db, event.event_id, 1)
                continue

            jobs_created += 1
            background_tasks.add_task(process_dm_job, job.id)

    new_event.processed = "done"
    db.commit()

    return {
        "status": "received",
        "jobs_created": jobs_created,
    }


@app.get("/stats")
def get_stats(db: Session = Depends(get_db)):
    delivered_count = (
        db.query(models.DMJob)
        .filter(models.DMJob.status == "delivered")
        .count()
    )

    failed_count = (
        db.query(models.DMJob)
        .filter(models.DMJob.status == "failed")
        .count()
    )

    queued_count = (
        db.query(models.DMJob)
        .filter(models.DMJob.status == "queued")
        .count()
    )

    duplicates_count = db.query(models.DuplicateEvent).count()

    return {
        "sent": delivered_count,
        "failed": failed_count,
        "queued": queued_count,
        "duplicates_blocked": duplicates_count,
    }
