"""In-app member notifications.

MemberNotification rows come from two sources:
1. Admin broadcast messages (with a NotificationBatch).
2. Automatic system notifications created here from model changes: RSVP
   decisions, points, membership payments, team requests, timetable
   publication, competition results and admin notices.

Automatic notifications are collected during a flush and written right after
the main transaction commits, so a failed action never leaves a notification
behind. System rows have no batch_id.
"""
import re
from datetime import datetime, timedelta

from sqlalchemy import and_, event, exists, inspect
from sqlalchemy.orm import Session, object_session

from app import db
from app.models import (
    Member,
    User,
    MemberNotification,
    News,
    RewardTransaction,
    RSVP,
    Event,
    MembershipPayment,
    Team,
    TeamMember,
    SessionWeek,
    Competition,
    CompetitionSubmission,
    CompetitionEnrollment,
    CompetitionTeamSubmission,
    CompetitionTeamEnrollment,
)

QUEUE_KEY = '_pending_member_notifications'
PROCESSING_KEY = '_processing_member_notifications'
_old_roles = {}


def _add_row(session, member_id, title, message):
    if not member_id:
        return
    if session.get(Member, member_id) is None:
        return
    session.add(MemberNotification(
        batch_id=None,
        member_id=member_id,
        title=(title or 'Club update')[:180],
        message=(message or '').strip(),
        sms_sent=False,
    ))


def notify_member(member, title, message):
    """Create one notification for a member. Returns True on success."""
    if not member or not getattr(member, 'id', None):
        return False
    try:
        db.session.add(MemberNotification(
            batch_id=None,
            member_id=member.id,
            title=(title or 'Club update')[:180],
            message=(message or '').strip(),
            sms_sent=False,
        ))
        db.session.commit()
        return True
    except Exception:
        db.session.rollback()
        try:
            from flask import current_app
            current_app.logger.exception('Failed to create member notification')
        except Exception:
            pass
        return False


def notify_members(members, title, message):
    """Create the same notification for many members. Returns row count."""
    seen = set()
    rows = []
    for member in members or []:
        if not member or not getattr(member, 'id', None) or member.id in seen:
            continue
        seen.add(member.id)
        rows.append(MemberNotification(
            batch_id=None,
            member_id=member.id,
            title=(title or 'Club update')[:180],
            message=(message or '').strip(),
            sms_sent=False,
        ))
    if not rows:
        return 0
    try:
        db.session.add_all(rows)
        db.session.commit()
        return len(rows)
    except Exception:
        db.session.rollback()
        try:
            from flask import current_app
            current_app.logger.exception('Failed to create member notifications')
        except Exception:
            pass
        return 0


# ---------------------------------------------------------------------------
# Change tracking
# ---------------------------------------------------------------------------

def _queue(session, kind, obj_id):
    if session is None:
        return
    session.info.setdefault(QUEUE_KEY, []).append((kind, obj_id))


@event.listens_for(Session, 'after_commit')
def _after_commit(session):
    if session.info.get(PROCESSING_KEY):
        return
    queue = session.info.pop(QUEUE_KEY, None)
    if not queue:
        return
    # The committed session cannot run new SQL yet. Use a short-lived session
    # on the same engine to write the notification rows.
    notif_session = Session(bind=session.get_bind())
    notif_session.info[PROCESSING_KEY] = True
    try:
        _process_queue(notif_session, queue)
        notif_session.commit()
    except Exception:
        notif_session.rollback()
        try:
            from flask import current_app
            current_app.logger.exception(
                'Failed to process member notifications. '
                'If the error mentions member_notification.batch_id, run: flask db upgrade'
            )
        except Exception:
            pass
    finally:
        notif_session.close()


@event.listens_for(Session, 'after_rollback')
def _after_rollback(session):
    if not session.info.get(PROCESSING_KEY):
        session.info.pop(QUEUE_KEY, None)


@event.listens_for(Event, 'after_insert')
def _event_after_insert(mapper, connection, target):
    # Only events that members can see in the member panel.
    if target.target_audience in ('everyone', 'members', 'paid_members'):
        _queue(object_session(target), 'new_event', target.id)


@event.listens_for(Event, 'after_update')
def _event_after_update(mapper, connection, target):
    if target.target_audience not in ('everyone', 'members', 'paid_members'):
        return
    changes = False
    for field in ('title', 'event_date', 'location', 'target_audience'):
        if inspect(target).attrs[field].history.has_changes():
            changes = True
            break
    if changes:
        _queue(object_session(target), 'event_updated', target.id)


@event.listens_for(RewardTransaction, 'after_insert')
def _reward_after_insert(mapper, connection, target):
    _queue(object_session(target), 'points', target.id)


@event.listens_for(RSVP, 'after_update')
def _rsvp_after_update(mapper, connection, target):
    hist = inspect(target).attrs.status.history
    if hist.has_changes() and target.status in ('approved', 'rejected'):
        _queue(object_session(target), 'rsvp', target.id)


@event.listens_for(MembershipPayment, 'after_insert')
def _payment_after_insert(mapper, connection, target):
    _queue(object_session(target), 'payment', target.id)


@event.listens_for(TeamMember, 'after_insert')
def _team_member_after_insert(mapper, connection, target):
    if target.status == 'pending':
        _queue(object_session(target), 'team_join_request', target.id)
    elif target.status == 'approved':
        _queue(object_session(target), 'team_member_added', target.id)


@event.listens_for(TeamMember, 'after_update')
def _team_member_after_update(mapper, connection, target):
    hist = inspect(target).attrs.status.history
    if not hist.has_changes():
        return
    old = hist.deleted[0] if hist.deleted else None
    new = target.status
    if old == 'pending' and new == 'approved':
        _queue(object_session(target), 'team_request_approved', target.id)
    elif old == 'pending' and new == 'rejected':
        _queue(object_session(target), 'team_request_rejected', target.id)
    elif new == 'approved' and old != 'approved':
        _queue(object_session(target), 'team_member_added', target.id)


@event.listens_for(SessionWeek, 'after_update')
def _session_week_after_update(mapper, connection, target):
    hist = inspect(target).attrs.status.history
    if hist.has_changes() and target.status == 'published':
        _queue(object_session(target), 'timetable_published', target.id)


@event.listens_for(News, 'after_insert')
def _news_after_insert(mapper, connection, target):
    _queue(object_session(target), 'news_created', target.id)


@event.listens_for(News, 'after_update')
def _news_after_update(mapper, connection, target):
    changes = False
    for field in ('title', 'content', 'category'):
        if inspect(target).attrs[field].history.has_changes():
            changes = True
            break
    if changes:
        _queue(object_session(target), 'news_updated', target.id)


@event.listens_for(Competition, 'after_insert')
def _competition_after_insert(mapper, connection, target):
    if target.status == 'published':
        _queue(object_session(target), 'competition_published', target.id)


@event.listens_for(Competition, 'after_update')
def _competition_after_update(mapper, connection, target):
    hist = inspect(target).attrs.status.history
    if not hist.has_changes():
        return
    if target.status == 'finalized':
        _queue(object_session(target), 'competition_results', target.id)
    elif target.status == 'published':
        _queue(object_session(target), 'competition_published', target.id)


@event.listens_for(CompetitionEnrollment, 'after_update')
def _enrollment_after_update(mapper, connection, target):
    status_hist = inspect(target).attrs.status.history
    notice_hist = inspect(target).attrs.admin_notice.history
    if (status_hist.has_changes() and target.status == 'disqualified') or notice_hist.has_changes():
        if target.status == 'disqualified' or (target.admin_notice or '').strip():
            _queue(object_session(target), 'enrollment_notice', target.id)


@event.listens_for(CompetitionTeamEnrollment, 'after_update')
def _team_enrollment_after_update(mapper, connection, target):
    status_hist = inspect(target).attrs.status.history
    notice_hist = inspect(target).attrs.admin_notice.history
    if (status_hist.has_changes() and target.status == 'disqualified') or notice_hist.has_changes():
        if target.status == 'disqualified' or (target.admin_notice or '').strip():
            _queue(object_session(target), 'team_enrollment_notice', target.id)


@event.listens_for(Team, 'after_update')
def _team_after_update(mapper, connection, target):
    hist = inspect(target).attrs.admin_notice.history
    if hist.has_changes() and (target.admin_notice or '').strip():
        _queue(object_session(target), 'team_notice', target.id)


@event.listens_for(User, 'before_update')
def _user_before_update(mapper, connection, target):
    # Stash the old role so after_update can detect demotion.
    # SQLAlchemy's history.deleted is empty in this version, so query the DB.
    try:
        from sqlalchemy import select
        stmt = select(User.role).where(User.id == target.id)
        old_role = connection.execute(stmt).scalar()
        if old_role is not None and old_role != target.role:
            _old_roles[id(target)] = old_role
    except Exception:
        pass


@event.listens_for(User, 'after_update')
def _user_after_update(mapper, connection, target):
    # Member account approved by admin.
    approved_hist = inspect(target).attrs.is_approved.history
    if approved_hist.has_changes() and target.is_approved:
        _queue(object_session(target), 'user_approved', target.id)
    # Member account activated or deactivated.
    active_hist = inspect(target).attrs.is_active_account.history
    if active_hist.has_changes():
        if target.is_active_account:
            _queue(object_session(target), 'account_activated', target.id)
        else:
            _queue(object_session(target), 'account_deactivated', target.id)
    # Member promoted to admin or demoted from admin.
    role_hist = inspect(target).attrs.role.history
    if role_hist.has_changes():
        if target.role == 'admin':
            _queue(object_session(target), 'promoted_to_admin', target.id)
        else:
            old_role = _old_roles.pop(id(target), None)
            if old_role == 'admin':
                _queue(object_session(target), 'demoted_from_admin', target.id)


# ---------------------------------------------------------------------------
# Notification builders
# ---------------------------------------------------------------------------

def _process_queue(session, queue):
    skip_competition_points = any(kind == 'competition_results' for kind, _ in queue)
    handlers = {
        'new_event': _handle_new_event,
        'event_updated': _handle_event_updated,
        'news_created': _handle_news_created,
        'news_updated': _handle_news_updated,
        'competition_published': _handle_competition_published,
        'points': _handle_points,
        'rsvp': _handle_rsvp,
        'payment': _handle_payment,
        'team_join_request': _handle_team_join_request,
        'team_request_approved': _handle_team_decision,
        'team_request_rejected': _handle_team_decision,
        'team_member_added': _handle_team_member_added,
        'timetable_published': _handle_timetable_published,
        'competition_results': _handle_competition_results,
        'enrollment_notice': _handle_enrollment_notice,
        'team_enrollment_notice': _handle_team_enrollment_notice,
        'team_notice': _handle_team_notice,
        'user_approved': _handle_user_approved,
        'account_activated': _handle_account_activated,
        'account_deactivated': _handle_account_deactivated,
        'promoted_to_admin': _handle_promoted_to_admin,
        'demoted_from_admin': _handle_demoted_from_admin,
    }
    seen = set()
    for kind, obj_id in queue:
        key = (kind, obj_id)
        if key in seen:
            continue
        seen.add(key)
        handler = handlers.get(kind)
        if not handler:
            continue
        try:
            handler(session, obj_id, skip_competition_points=skip_competition_points)
        except Exception:
            try:
                from flask import current_app
                current_app.logger.exception('Notification handler %s failed for id %s', kind, obj_id)
            except Exception:
                pass


def _event_audience_members(session, event):
    """Approved members who should hear about a club event."""
    query = session.query(Member).join(User, User.id == Member.user_id).filter(
        User.is_approved == True,
        User.is_active_account == True,
        User.role != 'admin',
    )
    if event.target_audience == 'paid_members':
        today = datetime.utcnow().date()
        active_payment = exists().where(and_(
            MembershipPayment.member_id == Member.id,
            MembershipPayment.start_date <= today,
            MembershipPayment.end_date >= today,
        ))
        query = query.filter(active_payment)
    return query.all()


def _event_details_text(event):
    when = event.event_date.strftime('%a, %b %d, %Y %H:%M')
    where = event.location or 'TBA'
    if event.target_audience == 'paid_members':
        audience = 'This event is for paid members only.'
    elif event.target_audience == 'members':
        audience = 'This event is for club members.'
    else:
        audience = 'This event is open to everyone.'
    description = ' '.join((event.description or '').split())
    if len(description) > 160:
        description = description[:157].rstrip() + '...'
    message = f'{event.title} is on {when} at {where}. {audience}'
    if description:
        message += f' {description}'
    message += ' Open Activities to see the event and RSVP.'
    return message


def _handle_new_event(session, event_id, **_kwargs):
    event = session.get(Event, event_id)
    if not event:
        return
    title = f'New event: {event.title}'
    message = _event_details_text(event)
    for member in _event_audience_members(session, event):
        _add_row(session, member.id, title, message)


def _handle_event_updated(session, event_id, **_kwargs):
    event = session.get(Event, event_id)
    if not event:
        return
    title = f'Event updated: {event.title}'
    message = _event_details_text(event)
    for member in _event_audience_members(session, event):
        _add_row(session, member.id, title, message)


def _all_audience_members(session):
    return session.query(Member).join(User, User.id == Member.user_id).filter(
        User.is_approved == True,
        User.is_active_account == True,
        User.role != 'admin',
    ).all()


def _news_message(news):
    category = (news.category or 'general').replace('_', ' ').title()
    content = ' '.join((news.content or '').split())
    if len(content) > 180:
        content = content[:177].rstrip() + '...'
    message = f'New club article ({category}): {news.title}.'
    if content:
        message += f' {content}'
    message += ' Open News to read the full article.'
    return message


def _handle_news_created(session, news_id, **_kwargs):
    news = session.get(News, news_id)
    if not news:
        return
    title = f'New event: {news.title}' if False else f'New article: {news.title}'
    message = _news_message(news)
    for member in _all_audience_members(session):
        _add_row(session, member.id, title, message)


def _handle_news_updated(session, news_id, **_kwargs):
    news = session.get(News, news_id)
    if not news:
        return
    title = f'Article updated: {news.title}'
    message = _news_message(news)
    for member in _all_audience_members(session):
        _add_row(session, member.id, title, message)


def _handle_points(session, tx_id, skip_competition_points=False):
    tx = session.get(RewardTransaction, tx_id)
    if not tx:
        return
    points = int(tx.points or 0)
    reason = (tx.reason or '').strip()
    if tx.transaction_type == 'competition':
        if skip_competition_points:
            return
        match = re.match(r'^Competition (\d+) - (.*?)(?: \((.*)\))?$', reason)
        if match:
            comp_id, comp_title, detail = match.groups()
            title = f'Competition result: {comp_title}'
            message = f'{points} club points were awarded'
            if detail:
                message += f' ({detail})'
            message += f'. Open competition {comp_id} to see full results.'
            _add_row(session, tx.member_id, title, message)
            return
    if tx.transaction_type == 'event_checkin' and tx.event_id:
        event = session.get(Event, tx.event_id)
        event_title = event.title if event else 'event'
        message = f'You checked in at {event_title}.'
        if points:
            message += f' +{points} club points were added to your account.'
        _add_row(session, tx.member_id, f'Event check-in recorded: {event_title}', message)
        return
    if points > 0:
        title = f'Points awarded: +{points}'
    else:
        title = f'Points deducted: {abs(points)}'
    member = session.get(Member, tx.member_id)
    total_text = ''
    if member is not None:
        total = session.query(db.func.sum(RewardTransaction.points)).filter(
            RewardTransaction.member_id == tx.member_id
        ).scalar() or 0
        total_text = f' Your new total is {total} points.'
    _add_row(session, tx.member_id, title, f'Reason: {reason}.{total_text}')


def _handle_rsvp(session, rsvp_id, **_kwargs):
    rsvp = session.get(RSVP, rsvp_id)
    if not rsvp or rsvp.status not in ('approved', 'rejected'):
        return
    # Find the member: first try member_id, then look up by email.
    member_id = rsvp.member_id
    if not member_id and rsvp.email:
        rsvp_email = (rsvp.email or '').strip().lower()
        user = session.query(User).filter(db.func.lower(db.func.trim(User.email)) == rsvp_email).first()
        if user and user.member:
            member_id = user.member.id
        else:
            try:
                print(f'RSVP notification skipped: no member matched email {rsvp.email!r} (user={user is not None}, member={bool(user and user.member)})', flush=True)
            except Exception:
                pass
    if not member_id:
        return
    event = session.get(Event, rsvp.event_id)
    if not event:
        return
    when = event.event_date.strftime('%a, %b %d, %Y %H:%M')
    where = event.location or 'TBA'
    if rsvp.status == 'approved':
        title = f'Event RSVP approved: {event.title}'
        message = f'Your RSVP for {event.title} on {when} at {where} is approved.'
        if rsvp.acceptance_code:
            message += f' Acceptance code: {rsvp.acceptance_code}.'
    else:
        title = f'Event RSVP not approved: {event.title}'
        message = f'Your RSVP for {event.title} on {when} at {where} was not approved. Contact the club for details.'
    _add_row(session, member_id, title, message)


def _handle_payment(session, payment_id, **_kwargs):
    payment = session.get(MembershipPayment, payment_id)
    if not payment:
        return
    paid_on = payment.payment_date.strftime('%d %b %Y') if payment.payment_date else ''
    valid_from = payment.start_date.strftime('%d %b %Y') if payment.start_date else ''
    valid_until = payment.end_date.strftime('%d %b %Y') if payment.end_date else ''
    method_label = payment.payment_method or 'not specified'
    _add_row(
        session, payment.member_id, 'Membership payment recorded',
        f'We recorded TSh {float(payment.amount or 0):,.0f} paid on {paid_on} ({method_label}). '
        f'Membership valid from {valid_from} to {valid_until}.',
    )


def _handle_team_join_request(session, team_member_id, **_kwargs):
    tm = session.get(TeamMember, team_member_id)
    if not tm or not tm.team:
        return
    team = tm.team
    requester = tm.member
    name = requester.full_name if requester else 'A member'
    leaders = session.query(TeamMember).filter_by(
        team_id=team.id, status='approved', is_leader=True
    ).all()
    for leader in leaders:
        _add_row(
            session, leader.member_id,
            f'New team join request: {team.name}',
            f'{name} requested to join {team.name}. Review the request in the Team hub.',
        )


def _handle_team_decision(session, team_member_id, **kwargs):
    tm = session.get(TeamMember, team_member_id)
    if not tm or not tm.team:
        return
    team = tm.team
    if tm.status == 'approved':
        _add_row(
            session, tm.member_id,
            f'Team request approved: {team.name}',
            f'Your request to join {team.name} was approved. You are now a member of the team.',
        )
    elif tm.status == 'rejected':
        _add_row(
            session, tm.member_id,
            f'Team request rejected: {team.name}',
            f'Your request to join {team.name} was not approved.',
        )


def _handle_team_member_added(session, team_member_id, **_kwargs):
    tm = session.get(TeamMember, team_member_id)
    if not tm or not tm.team or not tm.member:
        return
    # Skip the leader row created automatically when a member creates a team.
    if tm.is_leader and tm.approved_by_member_id == tm.member_id:
        return
    _add_row(
        session, tm.member_id,
        f'Added to team: {tm.team.name}',
        f'You were added to {tm.team.name} by the club. Open the Team hub to see your team.',
    )


def _handle_timetable_published(session, week_id, **_kwargs):
    week = session.get(SessionWeek, week_id)
    if not week:
        return
    members = session.query(Member).join(User, User.id == Member.user_id).filter(
        User.is_approved == True,
        User.is_active_account == True,
        User.role != 'admin',
    ).all()
    week_label = week.title or ('Week of ' + week.week_start.strftime('%d %b %Y'))
    start_label = week.week_start.strftime('%d %b %Y')
    end_label = week.week_end.strftime('%d %b %Y')
    for member in members:
        _add_row(
            session, member.id,
            f'Timetable published: {week_label}',
            f'A new weekly timetable is available ({start_label} to {end_label}). '
            'Open Learning Hub to see sessions, rooms and instructors.',
        )


def _handle_competition_published(session, competition_id, **_kwargs):
    competition = session.get(Competition, competition_id)
    if not competition:
        return
    query = session.query(Member).join(User, User.id == Member.user_id).filter(
        User.is_approved == True,
        User.is_active_account == True,
        User.role != 'admin',
    )
    starts = competition.starts_at.strftime('%a, %b %d, %Y %H:%M') if competition.starts_at else 'TBA'
    ends = competition.ends_at.strftime('%a, %b %d, %Y %H:%M') if competition.ends_at else 'TBA'
    description = ' '.join((competition.description or '').split())
    if len(description) > 140:
        description = description[:137].rstrip() + '...'
    title = f'New competition: {competition.title}'
    message = (
        f'{competition.title} ({competition.category}, {competition.frequency}) '
        f'is open from {starts} to {ends}.'
    )
    if competition.requires_paid_membership:
        message += ' Paid membership is required.'
    if description:
        message += f' {description}'
    message += ' Open Competitions to enroll.'
    for member in query.all():
        _add_row(session, member.id, title, message)


def _handle_competition_results(session, competition_id, **_kwargs):
    competition = session.get(Competition, competition_id)
    if not competition:
        return
    results = {}
    submissions = session.query(CompetitionSubmission).filter(
        CompetitionSubmission.competition_id == competition.id,
        CompetitionSubmission.status != 'disqualified',
    ).all()
    for sub in submissions:
        if not sub.member_id or not sub.rank:
            continue
        prev = results.get(sub.member_id)
        if not prev or sub.rank < prev[0]:
            results[sub.member_id] = (sub.rank, int(sub.points_awarded or 0), False)
    team_submissions = session.query(CompetitionTeamSubmission).filter(
        CompetitionTeamSubmission.competition_id == competition.id,
        CompetitionTeamSubmission.status != 'disqualified',
    ).all()
    for ts in team_submissions:
        if not ts.enrollment or not ts.rank:
            continue
        for snap in ts.enrollment.members.all():
            if not snap.member_id:
                continue
            prev = results.get(snap.member_id)
            if not prev or ts.rank < prev[0]:
                results[snap.member_id] = (ts.rank, int(ts.points_awarded or 0), True)
    for member_id, (rank, points, is_team) in results.items():
        who = 'Your team placed' if is_team else 'You placed'
        if points > 0:
            title = f'Competition result: {competition.title}'
            message = f'{who} #{rank} and {points} club points were awarded. Open the leaderboard to see full results.'
        else:
            title = f'Competition results published: {competition.title}'
            message = f'{who} #{rank}. Open the leaderboard to see full results.'
        _add_row(session, member_id, title, message)


def _handle_enrollment_notice(session, enrollment_id, **_kwargs):
    enrollment = session.get(CompetitionEnrollment, enrollment_id)
    if not enrollment:
        return
    competition = session.get(Competition, enrollment.competition_id)
    if not competition:
        return
    if enrollment.status == 'disqualified':
        title = f'Competition update: {competition.title}'
        message = f'You were disqualified from {competition.title}. Reason: {enrollment.disqualified_reason or "Contact admin for details."}'
    elif (enrollment.admin_notice or '').strip():
        title = f'Competition notice: {competition.title}'
        message = enrollment.admin_notice
    else:
        return
    _add_row(session, enrollment.member_id, title, message)


def _handle_team_enrollment_notice(session, enrollment_id, **_kwargs):
    enrollment = session.get(CompetitionTeamEnrollment, enrollment_id)
    if not enrollment:
        return
    competition = session.get(Competition, enrollment.competition_id)
    if not competition:
        return
    if enrollment.status == 'disqualified':
        title = f'Competition update: {competition.title}'
        message = f'Your team was disqualified from {competition.title}. Reason: {enrollment.disqualified_reason or "Contact admin for details."}'
    elif (enrollment.admin_notice or '').strip():
        title = f'Competition notice: {competition.title}'
        message = f'{enrollment.admin_notice}'
    else:
        return
    for snap in enrollment.members.all():
        _add_row(session, snap.member_id, title, message)


def _handle_team_notice(session, team_id, **_kwargs):
    team = session.get(Team, team_id)
    if not team or not (team.admin_notice or '').strip():
        return
    members = session.query(TeamMember).filter_by(team_id=team.id, status='approved').all()
    for tm in members:
        _add_row(session, tm.member_id, f'Team update: {team.name}', team.admin_notice)


def _member_for_user(session, user_id):
    """Return the Member row for a user, or None."""
    return session.query(Member).filter_by(user_id=user_id).first()


def _handle_user_approved(session, user_id, **_kwargs):
    member = _member_for_user(session, user_id)
    if not member:
        return
    _add_row(
        session, member.id,
        'Account approved',
        'Your club account has been approved. You can now access all member features.',
    )


def _handle_account_activated(session, user_id, **_kwargs):
    member = _member_for_user(session, user_id)
    if not member:
        return
    _add_row(
        session, member.id,
        'Account activated',
        'Your club account has been activated. You can now access all member features.',
    )


def _handle_account_deactivated(session, user_id, **_kwargs):
    member = _member_for_user(session, user_id)
    if not member:
        return
    _add_row(
        session, member.id,
        'Account deactivated',
        'Your club account has been deactivated. Please contact an administrator.',
    )


def _handle_promoted_to_admin(session, user_id, **_kwargs):
    member = _member_for_user(session, user_id)
    if not member:
        return
    _add_row(
        session, member.id,
        'Promoted to admin',
        'Your club account has been promoted to an admin role. You now have access to admin features.',
    )


def _handle_demoted_from_admin(session, user_id, **_kwargs):
    member = _member_for_user(session, user_id)
    if not member:
        return
    _add_row(
        session, member.id,
        'Role changed',
        'Your admin role has been removed. You are now a regular member.',
    )


def backfill_missing_notifications():
    """Create notifications for existing events, competitions and news.

    Existing content created before the automatic listeners existed would
    otherwise never appear in the member Notifications page. Rows are
    de-duplicated by member and title, so this is safe to run at every start.
    Returns the number of created rows.
    """
    session = db.session
    try:
        now = datetime.utcnow()
        members = _all_audience_members(session)
        if not members:
            return 0

        events = session.query(Event).filter(
            Event.target_audience.in_(['everyone', 'members', 'paid_members']),
            Event.event_date >= now,
        ).all()
        competitions = session.query(Competition).filter(
            Competition.status == 'published',
            Competition.ends_at >= now,
        ).all()
        news_items = session.query(News).filter(
            News.published_date >= now - timedelta(days=30),
        ).all()

        wanted_titles = set()
        for event in events:
            wanted_titles.add(f'New event: {event.title}')
        for competition in competitions:
            wanted_titles.add(f'New competition: {competition.title}')
        for news in news_items:
            wanted_titles.add(f'New article: {news.title}')
        existing = set()
        if wanted_titles:
            existing = set(session.query(
                MemberNotification.member_id, MemberNotification.title
            ).filter(
                MemberNotification.title.in_(wanted_titles)
            ).all())
        # Existing RSVP decision notifications (so we don't duplicate them).
        existing.update(session.query(
            MemberNotification.member_id, MemberNotification.title
        ).filter(
            MemberNotification.title.like('Event RSVP%')
        ).all())

        added = 0

        def _add_once(member_id, title, message):
            nonlocal added
            key = (member_id, title[:180])
            if key in existing:
                return
            _add_row(session, member_id, title, message)
            existing.add(key)
            added += 1

        for event in events:
            title = f'New event: {event.title}'
            message = _event_details_text(event)
            for member in _event_audience_members(session, event):
                _add_once(member.id, title, message)

        for competition in competitions:
            title = f'New competition: {competition.title}'
            starts = competition.starts_at.strftime('%a, %b %d, %Y %H:%M') if competition.starts_at else 'TBA'
            ends = competition.ends_at.strftime('%a, %b %d, %Y %H:%M') if competition.ends_at else 'TBA'
            description = ' '.join((competition.description or '').split())
            if len(description) > 140:
                description = description[:137].rstrip() + '...'
            message = (
                f'{competition.title} ({competition.category}, {competition.frequency}) '
                f'is open from {starts} to {ends}.'
            )
            if competition.requires_paid_membership:
                message += ' Paid membership is required.'
            if description:
                message += f' {description}'
            message += ' Open Competitions to enroll.'
            for member in members:
                _add_once(member.id, title, message)

        for news in news_items:
            title = f'New article: {news.title}'
            message = _news_message(news)
            for member in members:
                _add_once(member.id, title, message)

        # Backfill RSVP decision notifications for already-decided RSVPs.
        rsvps = session.query(RSVP).filter(
            RSVP.status.in_(['approved', 'rejected'])
        ).all()
        rsvp_created = 0
        rsvp_skipped = 0
        for rsvp in rsvps:
            member_id = rsvp.member_id
            if not member_id and rsvp.email:
                rsvp_email = (rsvp.email or '').strip().lower()
                user = session.query(User).filter(
                    db.func.lower(db.func.trim(User.email)) == rsvp_email
                ).first()
                if user and user.member:
                    member_id = user.member.id
            if not member_id:
                rsvp_skipped += 1
                continue
            event = session.get(Event, rsvp.event_id)
            if not event:
                continue
            when = event.event_date.strftime('%a, %b %d, %Y %H:%M')
            where = event.location or 'TBA'
            if rsvp.status == 'approved':
                title = f'Event RSVP approved: {event.title}'
                message = f'Your RSVP for {event.title} on {when} at {where} is approved.'
                if rsvp.acceptance_code:
                    message += f' Acceptance code: {rsvp.acceptance_code}.'
            else:
                title = f'Event RSVP not approved: {event.title}'
                message = f'Your RSVP for {event.title} on {when} at {where} was not approved. Contact the club for details.'
            key = (member_id, title[:180])
            if key in existing:
                continue
            _add_row(session, member_id, title, message)
            existing.add(key)
            added += 1
            rsvp_created += 1

        print(f'Backfill RSVP: created {rsvp_created}, skipped (no member) {rsvp_skipped} of {len(rsvps)} decided RSVPs.', flush=True)
        if added:
            session.commit()
        else:
            session.rollback()
        return added
    except Exception:
        session.rollback()
        try:
            from flask import current_app
            current_app.logger.exception('Could not backfill member notifications')
        except Exception:
            pass
        return 0
