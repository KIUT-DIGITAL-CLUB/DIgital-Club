from flask import request, render_template, make_response, url_for, flash
from flask_login import login_required, current_user
from app.routes.admin import admin_required
from app import db
from app.models import Member, User
import csv, io
from datetime import datetime

from app.models import (
    User, Member, Leader, News, Event, Project, Gallery, Topic, Newsletter,
    Blog, RSVP, Technology, RewardTransaction, Trophy, MemberTrophy,
    MembershipPayment, SystemSettings, FinancialPeriod, FinancialCategory,
    FinancialTransaction, Competition, CompetitionGuard, Team, TeamMember,
    DailyActiveUser, NotificationBatch, MemberNotification
)

def members():
    """View all members with payment status and role filters"""
    status_filter = request.args.get('status', 'all')  # all, valid, expired, none
    role_filter = request.args.get('role', 'all')  # all, admin, member
    search = request.args.get('search', '')
    course_filter = request.args.get('course', '')
    year_filter = request.args.get('year', '')
    access_filter = request.args.get('access', 'all')  # all, active, no_access
    alumni_only = request.args.get('alumni', '') == '1'
    page = request.args.get('page', 1, type=int) or 1
    per_page = request.args.get('per_page', 20, type=int) or 20
    per_page = max(10, min(per_page, 100))
    
    query = Member.query.join(User).filter(User.is_approved == True)
    
    # Apply role filter
    if role_filter == 'admin':
        query = query.filter(User.role == 'admin')
    elif role_filter == 'member':
        query = query.filter(User.role == 'student')
    
    # Apply course filter
    if course_filter:
        query = query.filter(Member.course.ilike(f'%{course_filter}%'))
    
    # Apply year filter
    if year_filter:
        query = query.filter(Member.year.ilike(f'%{year_filter}%'))
    
    # Apply access filter (active vs deactivated/no-access accounts)
    if access_filter == 'active':
        query = query.filter(User.is_active_account == True)
    elif access_filter == 'no_access':
        query = query.filter(User.is_active_account == False)
    
    # Apply alumni-only filter
    if alumni_only:
        query = query.filter(Member.year == 'Alumni')
    
    # Apply search filter
    if search:
        query = query.filter(
            db.or_(
                Member.full_name.ilike(f'%{search}%'),
                Member.member_id_number.ilike(f'%{search}%'),
                User.email.ilike(f'%{search}%')
            )
        )
    
    members = query.order_by(Member.full_name.asc()).all()
    
    # Filter by payment status
    if status_filter != 'all':
        filtered_members = []
        for member in members:
            member_status = member.get_membership_status()
            if status_filter == member_status:
                filtered_members.append(member)
        members = filtered_members
    
    # Paginate filtered members list
    total_filtered = len(members)
    total_pages = max((total_filtered + per_page - 1) // per_page, 1)
    if page > total_pages:
        page = total_pages
    start_idx = (page - 1) * per_page
    end_idx = start_idx + per_page
    members_page = members[start_idx:end_idx]

    # Get statistics
    all_members = Member.query.join(User).filter(User.is_approved == True).all()
    total_members = len(all_members)
    valid_count = sum(1 for m in all_members if m.get_membership_status() == 'valid')
    expired_count = sum(1 for m in all_members if m.get_membership_status() == 'expired')
    none_count = sum(1 for m in all_members if m.get_membership_status() == 'none')
    alumni_count = sum(1 for m in all_members if (m.year or '').strip() == 'Alumni')
    no_access_count = sum(1 for m in all_members if not getattr(m.user, 'is_active_account', True))
    
    # Role statistics
    admin_count = sum(1 for m in all_members if m.user.role == 'admin')
    member_count = sum(1 for m in all_members if m.user.role == 'student')
    super_admin_count = sum(1 for m in all_members if m.user.is_super_admin)
    
    # Get unique courses and years for filter dropdowns
    courses = db.session.query(Member.course).filter(
        Member.user_id.in_(db.session.query(User.id).filter(User.is_approved == True))
    ).distinct().all()
    years = db.session.query(Member.year).filter(
        Member.user_id.in_(db.session.query(User.id).filter(User.is_approved == True))
    ).distinct().all()
    
    return render_template('admin/members.html',
                         members=members_page,
                         current_status=status_filter,
                         current_role=role_filter,
                         search_query=search,
                         current_course=course_filter,
                         current_year=year_filter,
                         current_access=access_filter,
                         alumni_only=alumni_only,
                         alumni_count=alumni_count,
                         no_access_count=no_access_count,
                         courses=[c[0] for c in courses if c[0]],
                         years=[y[0] for y in years if y[0]],
                         total_members=total_members,
                         valid_count=valid_count,
                         expired_count=expired_count,
                         none_count=none_count,
                         admin_count=admin_count,
                         member_count=member_count,
                         super_admin_count=super_admin_count,
                         page=page,
                         per_page=per_page,
                         total_filtered=total_filtered,
                         total_pages=total_pages)


def export_members():
    """Export members/users as CSV report"""
    report_type = request.args.get('report_type', 'filtered')  # all_users, all_members, filtered
    status_filter = request.args.get('status', 'all')
    role_filter = request.args.get('role', 'all')
    search = request.args.get('search', '')
    course_filter = request.args.get('course', '')
    year_filter = request.args.get('year', '')
    access_filter = request.args.get('access', 'all')
    alumni_only = request.args.get('alumni', '') == '1'
    
    # Build query based on report type
    if report_type == 'all_users' or report_type == 'all_members':
        # Get all approved members regardless of filters
        query = Member.query.join(User).filter(User.is_approved == True)
    else:
        # Apply filters for filtered report
        query = Member.query.join(User).filter(User.is_approved == True)
        
        # Apply role filter
        if role_filter == 'admin':
            query = query.filter(User.role == 'admin')
        elif role_filter == 'member':
            query = query.filter(User.role == 'student')
        
        # Apply course filter
        if course_filter:
            query = query.filter(Member.course.ilike(f'%{course_filter}%'))
        
        # Apply year filter
        if year_filter:
            query = query.filter(Member.year.ilike(f'%{year_filter}%'))
        
        # Apply access filter
        if access_filter == 'active':
            query = query.filter(User.is_active_account == True)
        elif access_filter == 'no_access':
            query = query.filter(User.is_active_account == False)
        
        # Apply alumni-only filter
        if alumni_only:
            query = query.filter(Member.year == 'Alumni')
        
        # Apply search filter
        if search:
            query = query.filter(
                db.or_(
                    Member.full_name.ilike(f'%{search}%'),
                    Member.member_id_number.ilike(f'%{search}%'),
                    User.email.ilike(f'%{search}%')
                )
            )
    
    members = query.order_by(Member.full_name.asc()).all()
    
    # Filter by payment status if not all_users/all_members
    if report_type == 'filtered' and status_filter != 'all':
        filtered_members = []
        for member in members:
            member_status = member.get_membership_status()
            if status_filter == member_status:
                filtered_members.append(member)
        members = filtered_members
    
    # Create CSV in memory
    output = io.StringIO()
    writer = csv.writer(output)
    
    # Write header
    writer.writerow([
        'Member ID Number',
        'Full Name',
        'Email',
        'Phone',
        'Course',
        'Year',
        'Status',
        'Role',
        'Membership Status',
        'Total Points',
        'Member Since',
        'Title',
        'GitHub',
        'LinkedIn'
    ])
    
    # Write data rows
    for member in members:
        membership_status = member.get_membership_status()
        role = 'Super Admin' if member.user.is_super_admin else ('Admin' if member.user.role == 'admin' else 'Member')
        
        writer.writerow([
            member.member_id_number or '',
            member.full_name or '',
            member.user.email or '',
            member.phone or '',
            member.course or '',
            member.year or '',
            member.status or '',
            role,
            membership_status,
            member.get_total_points(),
            member.created_at.strftime('%Y-%m-%d') if member.created_at else '',
            member.title or '',
            member.github or '',
            member.linkedin or ''
        ])
    
    # Create response
    output.seek(0)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f'members_report_{report_type}_{timestamp}.csv'
    
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = f'attachment; filename={filename}'
    
    return response

