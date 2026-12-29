"""Read-only typed analytical views over snapshot-scoped scalar projections."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..atlas import AtlasService
from ..models import (
    ContinuingThread,
    ContinuingThreadMembership,
    Conversation,
    Message,
    MessageRevision,
    Participant,
    SnapshotMessageRevision,
)
from .grounding import (
    SnapshotWindow,
    TemporalBounds,
    as_utc,
    parse_russian_time_expr,
    resolve_participant_fuzzy,
)
from .packer import FactSkeleton, sanitize_inline_label
from .session_state import ObservatorySessionState
from .structured_results import period, person
from .tool_schemas import pct


@dataclass(frozen=True, slots=True)
class AnalyticalViewOutput:
    ok: bool
    skeleton: FactSkeleton | None = None
    handle_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    error_message: str | None = None


def _period(tb: TemporalBounds) -> dict[str, Any]:
    return dict(period(tb.label, tb.date_from, tb.date_to_exclusive))


def _view_reply_pairs(
    *,
    corpus_id: str,
    snapshot_id: str,
    state: ObservatorySessionState,
    all_rows: list[Any],
    tb: TemporalBounds,
    participant_id: str | None,
    lim: int,
) -> AnalyticalViewOutput:
    # Build lookup over full snapshot for reply target resolution, then filter directed
    # reply turns strictly by period and participant BEFORE applying limit (F17 fix!).
    by_conv_ext: dict[tuple[str, str], tuple[str, str | None, str | None]] = {}
    part_names: dict[str, str] = {}
    for mid, cid, ext_id, _rep, sid, pname, _dt in all_rows:
        rsid = sid if pname else None
        if rsid and pname:
            part_names[rsid] = pname
        if ext_id:
            by_conv_ext[(cid, ext_id)] = (mid, rsid, pname)

    pair_counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for _mid, cid, _ext, rep_ext, sid, pname, sent_at in all_rows:
        dt_utc = as_utc(sent_at)
        assert dt_utc is not None
        if tb.date_from is not None and dt_utc < tb.date_from:
            continue
        if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
            continue
        src_id = sid if pname else None
        if src_id is None or not rep_ext:
            continue
        tgt = by_conv_ext.get((cid, rep_ext))
        if tgt is None or tgt[1] is None or tgt[1] == src_id:
            continue
        tgt_id = tgt[1]
        if participant_id is not None and participant_id not in {src_id, tgt_id}:
            continue
        a_id, b_id = (src_id, tgt_id) if src_id < tgt_id else (tgt_id, src_id)
        if src_id == a_id:
            pair_counts[(a_id, b_id)][0] += 1
        else:
            pair_counts[(a_id, b_id)][1] += 1

    ranked_pairs = sorted(
        pair_counts.items(),
        key=lambda kv: (-(kv[1][0] + kv[1][1]), kv[0][0], kv[0][1]),
    )
    total_pairs = len(ranked_pairs)
    rows_out: list[dict[str, Any]] = []
    numbers: list[dict[str, Any]] = []
    facts = [
        f"Всего активных направленных пар ({tb.label}): {total_pairs} "
        f"(показано до {min(lim, total_pairs)})."
    ]
    for (a_id, b_id), (ab, ba) in ranked_pairs[:lim]:
        pa_b = state.bind_participant(
            corpus_id=corpus_id,
            participant_id=a_id,
            display_name=part_names[a_id],
        )
        pb_b = state.bind_participant(
            corpus_id=corpus_id,
            participant_id=b_id,
            display_name=part_names[b_id],
        )
        safe_a = sanitize_inline_label(pa_b.display_name, max_chars=36)
        safe_b = sanitize_inline_label(pb_b.display_name, max_chars=36)
        row = {
            "a": f"{pa_b.alias} ({safe_a})",
            "b": f"{pb_b.alias} ({safe_b})",
            "a_to_b": ab,
            "b_to_a": ba,
            "total": ab + ba,
        }
        rows_out.append(row)
        numbers.append(
            {
                "a": person(pa_b.alias, pa_b.display_name),
                "b": person(pb_b.alias, pb_b.display_name),
                "a_to_b": ab,
                "b_to_a": ba,
            }
        )
        facts.append(f"{row['a']} <-> {row['b']}: {ab} / {ba} (всего {ab + ba})")
    skeleton = FactSkeleton(
        title=f"Представление: направленные пары ({tb.label})",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        limitations=["Только разрешённые участники; вовлечённость ≠ согласие."],
        verified_summary_rail=facts[0],
        structured_payload={**_period(tb), "rows": numbers, "total_rows": total_pairs},
    )
    return AnalyticalViewOutput(
        ok=True,
        skeleton=skeleton,
        data={"rows": rows_out, "total_pairs": total_pairs},
    )


def _view_threads_catalog(
    *,
    session: Session,
    atlas: AtlasService,
    corpus_id: str,
    snapshot_id: str,
    state: ObservatorySessionState,
    all_rows: list[Any],
    tb: TemporalBounds,
    participant_id: str | None,
    lim: int,
) -> AnalyticalViewOutput:
    threads = atlas.list_threads(corpus_id, snapshot_id=snapshot_id)
    # Filter by period / person using exact snapshot+revision memberships BEFORE limit!
    allowed_mids: set[str] | None = None
    if tb.date_from is not None or tb.date_to_exclusive is not None or participant_id:
        allowed_mids = set()
        for mid, _cid, _ext, _rep, sid, pname, sent_at in all_rows:
            dt_utc = as_utc(sent_at)
            assert dt_utc is not None
            if tb.date_from is not None and dt_utc < tb.date_from:
                continue
            if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
                continue
            rsid = sid if pname else None
            if participant_id is not None and rsid != participant_id:
                continue
            allowed_mids.add(mid)

    filtered_threads: list[tuple[dict[str, Any], int | None]] = []
    if allowed_mids is None:
        filtered_threads = [(th, None) for th in threads]
    else:
        th_ids = [t["id"] for t in threads]
        mems_by_th: dict[str, set[str]] = defaultdict(set)
        if th_ids:
            for th_id, mid in session.execute(
                select(
                    ContinuingThreadMembership.thread_id,
                    ContinuingThreadMembership.message_id,
                )
                .join(
                    ContinuingThread,
                    ContinuingThread.id == ContinuingThreadMembership.thread_id,
                )
                .join(
                    SnapshotMessageRevision,
                    and_(
                        SnapshotMessageRevision.snapshot_id == snapshot_id,
                        SnapshotMessageRevision.message_id
                        == ContinuingThreadMembership.message_id,
                        SnapshotMessageRevision.revision_id
                        == ContinuingThreadMembership.revision_id,
                    ),
                )
                .where(
                    ContinuingThread.corpus_id == corpus_id,
                    ContinuingThread.snapshot_id == snapshot_id,
                    ContinuingThread.id.in_(th_ids),
                )
            ).all():
                mems_by_th[th_id].add(mid)
        for th in threads:
            matched_n = len(mems_by_th[th["id"]] & allowed_mids)
            if matched_n > 0:
                filtered_threads.append((th, matched_n))

    total_threads = len(filtered_threads)
    facts = [
        f"Продолжающихся тем ({tb.label}): {total_threads} "
        f"(показано до {min(lim, total_threads)})."
    ]
    rows_out: list[dict[str, Any]] = []
    numbers: list[dict[str, Any]] = []
    for th, matched_n in filtered_threads[:lim]:
        tb_bind = state.bind_thread(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            thread_id=th["id"],
            thread_key=th["thread_key"],
            title=th["title"],
        )
        safe_t = sanitize_inline_label(tb_bind.title, max_chars=50)
        total_members = th.get("member_count", 0)
        row: dict[str, Any] = {
            "alias": tb_bind.alias,
            "title": safe_t,
            "members": total_members,
        }
        if matched_n is not None:
            row["matched_members"] = matched_n
            facts.append(
                f"{tb_bind.alias} «{safe_t}» "
                f"(в фильтре {matched_n} из {total_members} репл. темы)"
            )
        else:
            facts.append(f"{tb_bind.alias} «{safe_t}» ({total_members} репл.)")
        rows_out.append(row)
        numbers.append(
            {
                "thread": {"alias": tb_bind.alias, "title": safe_t},
                "messages": total_members,
                **({"matching_messages": matched_n} if matched_n is not None else {}),
            }
        )
    skeleton = FactSkeleton(
        title=f"Представление: каталог тем ({tb.label})",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        verified_summary_rail=facts[0],
        structured_payload={**_period(tb), "rows": numbers, "total_rows": total_threads},
    )
    return AnalyticalViewOutput(
        ok=True,
        skeleton=skeleton,
        data={"rows": rows_out, "total_threads": total_threads},
    )


def _view_participants_summary(
    *,
    corpus_id: str,
    snapshot_id: str,
    state: ObservatorySessionState,
    filtered: list[tuple[str, str | None, str | None, datetime]],
    tb: TemporalBounds,
    lim: int,
    least_active_first: bool,
) -> AnalyticalViewOutput:
    counts: Counter[tuple[str, str]] = Counter()
    unresolved_cnt = 0
    for _mid, rsid, pname, _dt in filtered:
        if rsid is None or not pname:
            unresolved_cnt += 1
        else:
            counts[(rsid, pname)] += 1
    sign = 1 if least_active_first else -1
    ranked = sorted(counts.items(), key=lambda kv: (sign * kv[1], kv[0][1].casefold(), kv[0][0]))
    facts = [
        f"Сводка участников ({tb.label}): {len(ranked)} разрешённых участников, "
        f"неразрешённых сообщений исключено: {unresolved_cnt}."
        + (" Список начинается с тех, кто пишет меньше всех." if least_active_first else "")
    ]
    rows_out: list[dict[str, Any]] = []
    for (pid, pname), cnt in ranked[:lim]:
        pb = state.bind_participant(
            corpus_id=corpus_id, participant_id=pid, display_name=pname
        )
        safe_p = sanitize_inline_label(pname, max_chars=40)
        rows_out.append({"alias": pb.alias, "name": safe_p, "messages": cnt})
        facts.append(f"{pb.alias} {safe_p}: {cnt} сообщений")
    skeleton = FactSkeleton(
        title=f"Представление: участники ({tb.label})",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        limitations=[
            "Неразрешённые отправители исключены из таблицы участников.",
            *(
                ["Участники, которые не написали ни одного сообщения, не показаны."]
                if least_active_first
                else []
            ),
        ],
        verified_summary_rail=facts[0],
        structured_payload={
            **_period(tb),
            "rows": [
                {"person": person(row["alias"], row["name"]), "messages": row["messages"]}
                for row in rows_out
            ],
            "total_rows": len(ranked),
            "unresolved_sender_messages": unresolved_cnt,
        },
    )
    return AnalyticalViewOutput(
        ok=True,
        skeleton=skeleton,
        data={"rows": rows_out, "total_participants": len(ranked)},
    )


def _view_monthly_activity(
    *,
    corpus_id: str,
    snapshot_id: str,
    filtered: list[tuple[str, str | None, str | None, datetime]],
    tb: TemporalBounds,
    lim: int,
    person_label: str | None,
) -> AnalyticalViewOutput:
    scope = f"{tb.label}, {person_label}" if person_label else tb.label
    by_month: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    month_authors: dict[str, set[str]] = defaultdict(set)
    for _mid, rsid, _pname, dt_utc in filtered:
        ym = dt_utc.strftime("%Y-%m")
        by_month[ym][0] += 1
        if rsid is not None:
            month_authors[ym].add(rsid)
        else:
            by_month[ym][1] += 1
    ordered_months = sorted(by_month)
    total_months = len(ordered_months)
    # Keep the MOST RECENT `lim` months and disclose truncation honestly (R2-9 fix!)
    shown_months = ordered_months[-lim:] if total_months > lim else ordered_months
    omitted_months = total_months - len(shown_months)
    if omitted_months > 0:
        summary_line = (
            f"Помесячная активность ({scope}): всего месяцев — {total_months}, "
            f"показаны последние {len(shown_months)} "
            f"(более ранние {omitted_months} скрыты по лимиту limit={lim})."
        )
    else:
        summary_line = (
            f"Помесячная активность ({scope}): месяцев с сообщениями — {total_months}."
        )
    total_messages = sum(total for total, _unresolved in by_month.values())
    facts = [summary_line, f"Всего сообщений ({scope}): {total_messages}."]
    if total_months > 1:
        most = max(total for total, _unresolved in by_month.values())
        busiest = [ym for ym in ordered_months if by_month[ym][0] == most]
        facts.append(
            f"Самый активный месяц: {busiest[0]} ({most} сообщ.)."
            if len(busiest) == 1
            else f"Самые активные месяцы: {', '.join(busiest)} (по {most} сообщ.)."
        )
    rows_out: list[dict[str, Any]] = []
    for ym in shown_months:
        total_m, unres_m = by_month[ym]
        authors_n = len(month_authors[ym])
        rows_out.append(
            {
                "month": ym,
                "messages": total_m,
                "resolved_authors": authors_n,
                "unresolved_messages": unres_m,
            }
        )
        facts.append(
            f"{ym}: {total_m} сообщ., {authors_n} разреш. авторов, "
            f"{unres_m} неразреш. сообщ."
        )
    skeleton = FactSkeleton(
        title=f"Представление: активность по месяцам ({scope})",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        limitations=(
            [
                f"Показаны последние {len(shown_months)} из {total_months} месяцев; "
                "увеличьте limit или сузьте period для просмотра более ранних месяцев."
            ]
            if omitted_months > 0
            else []
        ),
        verified_summary_rail=summary_line,
        structured_payload={
            **_period(tb),
            "rows": [
                {
                    "month": row["month"],
                    "messages": row["messages"],
                    "participants": row["resolved_authors"],
                    "unresolved_sender_messages": row["unresolved_messages"],
                }
                for row in rows_out
            ],
            "total_rows": total_months,
            "messages": total_messages,
        },
    )
    return AnalyticalViewOutput(
        ok=True,
        skeleton=skeleton,
        data={
            "rows": rows_out,
            "total_months": total_months,
            "omitted_earlier_months": omitted_months,
        },
    )


def _view_unresolved_audit(
    *,
    corpus_id: str,
    snapshot_id: str,
    state: ObservatorySessionState,
    bind_message_ids: Callable[[list[str]], list[str]],
    filtered: list[tuple[str, str | None, str | None, datetime]],
    tb: TemporalBounds,
    lim: int,
) -> AnalyticalViewOutput:
    unres_ids = [mid for mid, rsid, _p, _dt in filtered if rsid is None]
    aliases = bind_message_ids(unres_ids[:lim])
    handle_id = None
    if aliases:
        handle_id = state.create_handle(
            source_tool="query_observatory_views",
            summary=f"unresolved_audit ({tb.label})",
            message_aliases=aliases,
            metadata={"kind": "unresolved_senders"},
        ).handle_id
    facts = [
        f"Аудит неразрешённых отправителей ({tb.label}): "
        f"{len(unres_ids)} из {len(filtered)} сообщений "
        f"({pct(len(unres_ids) / max(len(filtered), 1))})."
    ]
    skeleton = FactSkeleton(
        title=f"Представление: аудит неразрешённых отправителей ({tb.label})",
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        facts=facts,
        limitations=[
            "Эти реплики доступны в исходном контексте, но исключены "
            "из персональных рейтингов."
        ],
        verified_summary_rail=facts[0],
        handle_id=handle_id,
        structured_payload={
            **_period(tb),
            "messages": len(filtered),
            "unresolved_sender_messages": len(unres_ids),
        },
    )
    return AnalyticalViewOutput(
        ok=True,
        skeleton=skeleton,
        handle_id=handle_id,
        data={"unresolved_count": len(unres_ids), "total_count": len(filtered)},
    )


def execute_observatory_view(
    *,
    session: Session,
    atlas: AtlasService,
    corpus_id: str,
    snapshot_id: str,
    window: SnapshotWindow,
    state: ObservatorySessionState,
    bind_message_ids: Callable[[list[str]], list[str]],
    view: str = "participants_summary",
    period: str | None = None,
    person: str | None = None,
    limit: int = 15,
    least_active_first: bool = False,
) -> AnalyticalViewOutput:
    """Execute one read-only typed analytical view over snapshot-scoped scalar projections."""
    v = (view or "participants_summary").strip().lower()
    if v not in {
        "participants_summary",
        "monthly_activity",
        "reply_pairs",
        "threads_catalog",
        "unresolved_audit",
    }:
        return AnalyticalViewOutput(
            ok=False,
            error_message=(
                f"Неизвестное представление '{view}'. Допустимо: participants_summary, "
                "monthly_activity, reply_pairs, threads_catalog, unresolved_audit."
            ),
        )

    lim = max(1, min(int(limit), 50))
    tb = parse_russian_time_expr(
        period,
        archive_min=window.archive_min,
        archive_max=window.archive_max,
    )

    participant_id: str | None = None
    pr = None
    if person:
        pr = resolve_participant_fuzzy(session, corpus_id, person, session_state=state)
        if pr.status != "resolved":
            return AnalyticalViewOutput(
                ok=False,
                error_message=pr.steering_message or "Участник не найден.",
            )
        participant_id = pr.participant_id

    # Load lightweight snapshot-scoped scalar columns ONLY (never loading MessageRevision.text,
    # while still joining MessageRevision to enforce composite snapshot/revision integrity).
    stmt = (
        select(
            Message.id,
            Message.conversation_id,
            Message.external_id,
            Message.reply_to_external_id,
            Message.sender_id,
            Participant.display_name,
            Message.sent_at,
        )
        .select_from(SnapshotMessageRevision)
        .join(Message, Message.id == SnapshotMessageRevision.message_id)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(
            MessageRevision,
            and_(
                MessageRevision.id == SnapshotMessageRevision.revision_id,
                MessageRevision.message_id == Message.id,
            ),
        )
        .outerjoin(
            Participant,
            and_(
                Participant.id == Message.sender_id,
                Participant.corpus_id == corpus_id,
            ),
        )
        .where(
            SnapshotMessageRevision.snapshot_id == snapshot_id,
            Conversation.corpus_id == corpus_id,
            Message.message_type == "message",
        )
        .order_by(Message.sent_at.asc(), Message.id.asc())
    )
    if participant_id is not None and v != "reply_pairs":
        stmt = stmt.where(Message.sender_id == participant_id)
    all_rows = list(session.execute(stmt).all())

    if v == "reply_pairs":
        return _view_reply_pairs(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            state=state,
            all_rows=all_rows,
            tb=tb,
            participant_id=participant_id,
            lim=lim,
        )

    if v == "threads_catalog":
        return _view_threads_catalog(
            session=session,
            atlas=atlas,
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            state=state,
            all_rows=all_rows,
            tb=tb,
            participant_id=participant_id,
            lim=lim,
        )

    filtered: list[tuple[str, str | None, str | None, datetime]] = []
    for mid, _cid, _ext, _rep, sid, pname, sent_at in all_rows:
        dt_utc = as_utc(sent_at)
        assert dt_utc is not None
        if tb.date_from is not None and dt_utc < tb.date_from:
            continue
        if tb.date_to_exclusive is not None and dt_utc >= tb.date_to_exclusive:
            continue
        resolved_sid = sid if pname else None
        if participant_id is not None and resolved_sid != participant_id:
            continue
        filtered.append((mid, resolved_sid, pname, dt_utc))

    if v == "participants_summary":
        return _view_participants_summary(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            state=state,
            filtered=filtered,
            tb=tb,
            lim=lim,
            least_active_first=least_active_first,
        )

    if v == "monthly_activity":
        return _view_monthly_activity(
            corpus_id=corpus_id,
            snapshot_id=snapshot_id,
            filtered=filtered,
            tb=tb,
            lim=lim,
            person_label=(
                f"{pr.alias} {sanitize_inline_label(pr.display_name or '', max_chars=40)}"
                if pr is not None
                else None
            ),
        )

    return _view_unresolved_audit(
        corpus_id=corpus_id,
        snapshot_id=snapshot_id,
        state=state,
        bind_message_ids=bind_message_ids,
        filtered=filtered,
        tb=tb,
        lim=lim,
    )
