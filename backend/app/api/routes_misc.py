"""Analytics, categories/rules/aliases, instruments, jobs, settings and the live-update stream."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.api.deps import current_user, parse_filters, user_settings
from app.api.schemas import (
    AliasIn, AliasOut, CategoryIn, CategoryOut, InstrumentOut, InstrumentPatch, JobOut, RuleIn, RuleOut,
)
from app.core.config import USER_OVERRIDABLE, Settings, flatten, get_settings, validate_user_overrides
from app.db.models import Category, CategoryRule, Instrument, JobRun, MailAccount, MerchantAlias, Transaction, User
from app.db.session import SessionLocal, get_db
from app.services import analytics
from app.services.analytics import Filters
from app.services.categories import recategorize_all

router = APIRouter(prefix="/api", tags=["dashboard"])


# ------------------------------------------------------------------ analytics
@router.get("/analytics/summary")
def a_summary(f: Filters = Depends(parse_filters), user: User = Depends(current_user),
              st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    return analytics.summary(db, user.id, f, st.app.timezone)


@router.get("/analytics/timeseries")
def a_timeseries(granularity: analytics.Granularity = "month", group_by: analytics.GroupBy = "none",
                 f: Filters = Depends(parse_filters), user: User = Depends(current_user),
                 st: Settings = Depends(user_settings), db: Session = Depends(get_db)):
    return analytics.timeseries(db, user.id, f, st.app.timezone, granularity, group_by, st.app.fiscal_year_start_month)


@router.get("/analytics/breakdown")
def a_breakdown(by: str = Query("category", pattern="^(category|instrument_type|bank|merchant|instrument)$"),
                limit: int = Query(12, le=100), f: Filters = Depends(parse_filters),
                user: User = Depends(current_user), st: Settings = Depends(user_settings),
                db: Session = Depends(get_db)):
    if not f.direction:
        f.direction = "debit"
    return analytics.breakdown(db, user.id, f, st.app.timezone, by, limit)


@router.get("/analytics/filters")
def a_filters(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return analytics.filter_options(db, user.id)


# ------------------------------------------------------------------ categories
def _own(db: Session, model, user: User, obj_id: int):
    obj = db.get(model, obj_id)
    if obj is None or obj.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    return obj


@router.get("/categories", response_model=list[CategoryOut])
def list_categories(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Category).where(Category.user_id == user.id).order_by(Category.name)).all()


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if db.scalar(select(Category).where(Category.user_id == user.id, Category.name == body.name)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Category exists")
    c = Category(user_id=user.id, **body.model_dump())
    db.add(c)
    db.commit()
    return c


@router.patch("/categories/{cat_id}", response_model=CategoryOut)
def update_category(cat_id: int, body: CategoryIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _own(db, Category, user, cat_id)
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    user.data_version += 1
    db.commit()
    return c


@router.delete("/categories/{cat_id}", status_code=204)
def delete_category(cat_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _own(db, Category, user, cat_id)
    # transactions fall back to Unassigned (or their other category source)
    db.execute(update(Transaction).where(Transaction.user_category_id == c.id).values(user_category_id=None))
    db.execute(update(Transaction).where(Transaction.auto_category_id == c.id)
               .values(auto_category_id=None, auto_category_source="none"))
    db.flush()
    for t in db.scalars(select(Transaction).where(Transaction.category_id == c.id)):
        t._refresh_effective()
    db.delete(c)
    user.data_version += 1
    db.commit()


@router.get("/rules", response_model=list[RuleOut])
def list_rules(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(CategoryRule).where(CategoryRule.user_id == user.id)
                      .order_by(CategoryRule.priority, CategoryRule.id)).all()


@router.post("/rules", response_model=RuleOut, status_code=201)
def create_rule(body: RuleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    _own(db, Category, user, body.category_id)
    r = CategoryRule(user_id=user.id, source="user", **body.model_dump())
    db.add(r)
    db.commit()
    return r


@router.patch("/rules/{rule_id}", response_model=RuleOut)
def update_rule(rule_id: int, body: RuleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = _own(db, CategoryRule, user, rule_id)
    _own(db, Category, user, body.category_id)
    for k, v in body.model_dump().items():
        setattr(r, k, v)
    db.commit()
    return r


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_own(db, CategoryRule, user, rule_id))
    db.commit()


@router.post("/categories/recategorize")
def recategorize(user: User = Depends(current_user), st: Settings = Depends(user_settings),
                 db: Session = Depends(get_db)):
    n = recategorize_all(db, user, st)
    db.commit()
    return {"processed": n}


@router.get("/merchant-aliases", response_model=list[AliasOut])
def list_aliases(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(MerchantAlias).where(MerchantAlias.user_id == user.id)).all()


@router.post("/merchant-aliases", response_model=AliasOut, status_code=201)
def create_alias(body: AliasIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    a = MerchantAlias(user_id=user.id, **body.model_dump())
    db.add(a)
    db.commit()
    return a


@router.delete("/merchant-aliases/{alias_id}", status_code=204)
def delete_alias(alias_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_own(db, MerchantAlias, user, alias_id))
    db.commit()


# ------------------------------------------------------------------ instruments
@router.get("/instruments", response_model=list[InstrumentOut])
def list_instruments(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return db.scalars(select(Instrument).where(Instrument.user_id == user.id)
                      .order_by(Instrument.bank_name, Instrument.instrument_type)).all()


@router.patch("/instruments/{inst_id}", response_model=InstrumentOut)
def patch_instrument(inst_id: int, body: InstrumentPatch, user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    i = _own(db, Instrument, user, inst_id)
    if body.nickname is not None:
        i.nickname = body.nickname.strip() or None
    if body.owner_verified is not None:
        i.owner_verified = body.owner_verified
    user.data_version += 1
    db.commit()
    return i


# ------------------------------------------------------------------ jobs
@router.get("/jobs", response_model=list[JobOut])
def list_jobs(limit: int = Query(50, le=500), job_type: str | None = None, user: User = Depends(current_user),
              db: Session = Depends(get_db)):
    q = select(JobRun).options(selectinload(JobRun.accounts)).order_by(JobRun.requested_at.desc()).limit(limit)
    q = q.where(JobRun.user_id == user.id) if not user.is_admin else q.where(
        or_(JobRun.user_id == user.id, JobRun.user_id.is_(None)))
    if job_type:
        q = q.where(JobRun.job_type == job_type)
    return db.scalars(q).all()


# ------------------------------------------------------------------ settings
_SECRET_HINTS = ("secret", "password", "key", "token", "fernet", "jwt")


@router.get("/settings")
def get_user_settings(user: User = Depends(current_user), st: Settings = Depends(user_settings)):
    flat = flatten(json.loads(st.model_dump_json(exclude={"config_dir"})))
    effective = {k: flat.get(k) for k in sorted(USER_OVERRIDABLE)}
    server = {k: v for k, v in flat.items()
              if k not in USER_OVERRIDABLE and not any(h in k.lower() for h in _SECRET_HINTS)
              and not k.startswith("database.")}
    return {"effective": effective, "overrides": user.settings or {}, "server": server}


@router.put("/settings")
def put_user_settings(body: dict[str, Any], user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        user.settings = validate_user_overrides(body)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    # a changed sync interval applies from now on
    db.execute(update(MailAccount).where(MailAccount.user_id == user.id).values(next_sync_at=None))
    user.data_version += 1
    db.commit()
    return {"overrides": user.settings}


# ------------------------------------------------------------------ live updates (SSE)
@router.get("/events")
async def events(request: Request, user: User = Depends(current_user)):
    interval = get_settings().ui.sse_check_seconds
    uid = user.id

    def version() -> int:
        with SessionLocal() as s:
            return s.scalar(select(User.data_version).where(User.id == uid)) or 0

    async def stream():
        last = await asyncio.to_thread(version)
        yield f"event: hello\ndata: {json.dumps({'version': last})}\n\n"
        idle = 0
        while not await request.is_disconnected():
            await asyncio.sleep(interval)
            current = await asyncio.to_thread(version)
            if current != last:
                last = current
                idle = 0
                yield f"event: data\ndata: {json.dumps({'version': current})}\n\n"
            else:
                idle += interval
                if idle >= 25:  # keep proxies from closing the stream
                    idle = 0
                    yield ": ping\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
