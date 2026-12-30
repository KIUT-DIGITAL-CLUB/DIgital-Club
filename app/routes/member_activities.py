"""Member Activities page and enhanced notification routes.

Kept in a separate blueprint so the main member module stays unchanged.
Registered before member_bp so its /notifications GET route is used.
"""
from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db
from app.models import (
    Competition,
    Election,
    Event,
    MemberNotification,
    News,
    Project,
    RSVP,
)

member_activities_bp = Blueprint('member_activities', __name__)


def _notification_category(item):
    """Derive a clear category label for a notification."""
    if getattr(item, 'batch_id', None):
        return 'Club notice'
    title = item.title or ''
    if title.startswith('New article') or title.startswith('Article updated'):
        return 'News'
    if title.startswith('Event check-in') or title.startswith('Points '):
        return 'Points'
    if title.startswith('Event '):
        return 'Event'
    if title.startswith('Competition ') or title.startswith('New competition') or title.startswith('Submission '):
        return 'Competition'
    if title.startswith('Timetable '):
        return 'Timetable'
    if title.startswith('Membership '):
        return 'Membership'
    if title.startswith('Team ') or title.startswith('New team') or title.startswith('Added to team'):
        return 'Team'
    return 'Club notice'


def _notification_action(item):
    """Return (label, url) for the page related to a notification."""
    if getattr(item, 'batch_id', None):
        return None
    title = item.title or ''
    try:
        if title.startswith('New article:') or title.startswith('Article updated:'):
            article_title = title.split(':', 1)[1].strip()
            news = News.query.filter_by(title=article_title).order_by(News.id.desc()).first()
            if news:
                return ('Open article', url_for('main.news_detail', news_id=news.id))
            return ('Open News', url_for('main.news'))
        if title.startswith(('New competition:', 'Competition result:',
                             'Competition results published:', 'Competition update:',
                             'Competition notice:')):
            comp_title = title.split(':', 1)[1].strip()
            competition = Competition.query.filter_by(title=comp_title).order_by(Competition.id.desc()).first()
            if competition:
                return ('Open competition', url_for('member.competition_detail', competition_id=competition.id))
            return ('Open Competitions', url_for('member.competitions_weekly'))
        if title.startswith(('New event:', 'Event updated:', 'Event RSVP', 'Event check-in')):
            return ('Open Activities', url_for('member_activities.activities'))
        if title.startswith('Timetable'):
            return ('Open Timetable', url_for('member.sessions_timetable'))
        if title.startswith(('Team ', 'New team', 'Added to team')):
            return ('Open Teams', url_for('member.teams_hub'))
        if title.startswith('Membership payment'):
            return ('Open Membership', url_for('member.membership'))
        if title.startswith(('Points ', 'Competition result:')):
            return ('Open Rankings', url_for('member.competitions_rankings'))
    except Exception:
        return None
    return None


@member_activities_bp.route('/notifications')
@login_required
def notifications():
    member = current_user.member
    if not member:
        flash('Please complete your profile first.', 'warning')
        return redirect(url_for('member.profile'))
    page = request.args.get('page', 1, type=int)
    notification_filter = request.args.get('filter', 'all')
    if notification_filter not in ('all', 'unread'):
        notification_filter = 'all'
    member_query = MemberNotification.query.filter_by(member_id=member.id)
    total_count = member_query.count()
    unread_count = member_query.filter_by(is_read=False).count()
    base_query = member_query
    if notification_filter == 'unread':
        base_query = base_query.filter_by(is_read=False)
    query = base_query.order_by(
        MemberNotification.created_at.desc(),
        MemberNotification.id.desc()
    )
    pagination = query.paginate(page=page, per_page=12, error_out=False)
    for item in pagination.items:
        item.display_category = _notification_category(item)
    return render_template(
        'member/notifications.html',
        notifications=pagination.items,
        pagination=pagination,
        unread_count=unread_count,
        total_count=total_count,
        notification_filter=notification_filter,
    )


@member_activities_bp.route('/notifications/read-all', methods=['POST'])
@login_required
def notifications_read_all():
    member = current_user.member
    if not member:
        flash('Please complete your profile first.', 'warning')
        return redirect(url_for('member.profile'))
    updated = MemberNotification.query.filter_by(member_id=member.id, is_read=False).update(
        {'is_read': True, 'read_at': datetime.utcnow()},
        synchronize_session=False,
    )
    db.session.commit()
    if updated:
        flash('All notifications marked as read.', 'success')
    else:
        flash('You have no unread notifications.', 'info')
    return redirect(url_for('member_activities.notifications'))


@member_activities_bp.route('/notifications/<int:notification_id>', methods=['GET'])
@login_required
def notification_detail(notification_id):
    member = current_user.member
    if not member:
        flash('Please complete your profile first.', 'warning')
        return redirect(url_for('member.profile'))
    notification = MemberNotification.query.filter_by(
        id=notification_id, member_id=member.id
    ).first_or_404()
    if not notification.is_read:
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
    notification.display_category = _notification_category(notification)
    notification_action = _notification_action(notification)
    return render_template(
        'member/notification_detail.html',
        notification=notification,
        notification_action=notification_action,
    )


@member_activities_bp.route('/activities')
@login_required
def activities():
    member = current_user.member
    if not member:
        flash('Please complete your profile first.', 'warning')
        return redirect(url_for('member.profile'))

    tab = request.args.get('tab', 'events')
    if tab not in ('events', 'projects'):
        tab = 'events'

    now = datetime.utcnow()
    # Public ("everyone"), member and paid-member events all belong here.
    query = Event.query.filter(Event.target_audience.in_(['everyone', 'members', 'paid_members']))
    if not (member and member.has_valid_membership()):
        query = query.filter(Event.target_audience.in_(['everyone', 'members']))
    events_all = query.order_by(Event.event_date.asc()).all()
    upcoming_events = [e for e in events_all if e.event_date >= now]
    past_events = [e for e in events_all if e.event_date < now]

    my_rsvps = {}
    registered_counts = {}
    if events_all:
        event_ids = [e.id for e in events_all]
        rsvps = RSVP.query.filter(
            RSVP.member_id == member.id,
            RSVP.event_id.in_(event_ids),
        ).all()
        my_rsvps = {r.event_id: r for r in rsvps}
        all_rsvps = RSVP.query.filter(
            RSVP.event_id.in_(event_ids),
            RSVP.status != 'rejected',
        ).all()
        for r in all_rsvps:
            registered_counts[r.event_id] = registered_counts.get(r.event_id, 0) + 1

    # Open election voting, as shown on the prototype Activities page.
    open_election = None
    try:
        voting_elections = Election.query.filter_by(status='voting').order_by(
            Election.created_at.desc()
        ).all()
        for election in voting_elections:
            if election.is_voting_open():
                open_election = election
                break
    except Exception:
        open_election = None

    events_filter = request.args.get('events', 'upcoming')
    if events_filter not in ('upcoming', 'past'):
        events_filter = 'upcoming'

    project_q = (request.args.get('q') or '').strip()
    project_visibility = request.args.get('visibility', 'all')
    if project_visibility not in ('all', 'public', 'private'):
        project_visibility = 'all'
    projects_query = Project.query.filter_by(member_id=member.id)
    if project_q:
        like = f'%{project_q}%'
        projects_query = projects_query.filter(db.or_(
            Project.title.ilike(like),
            Project.description.ilike(like),
            Project.technologies.ilike(like),
        ))
    if project_visibility == 'public':
        projects_query = projects_query.filter(Project.is_public.is_(True))
    elif project_visibility == 'private':
        projects_query = projects_query.filter(Project.is_public.is_(False))
    projects = projects_query.order_by(Project.created_at.desc()).all()
    total_projects = Project.query.filter_by(member_id=member.id).count()

    return render_template(
        'member/activities.html',
        tab=tab,
        events_filter=events_filter,
        upcoming_events=upcoming_events,
        past_events=past_events,
        my_rsvps=my_rsvps,
        registered_counts=registered_counts,
        open_election=open_election,
        projects=projects,
        total_projects=total_projects,
        project_q=project_q,
        project_visibility=project_visibility,
        now=now,
    )
