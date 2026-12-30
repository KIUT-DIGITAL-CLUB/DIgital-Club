from flask import request, render_template, make_response, url_for, flash
from flask_login import login_required, current_user
from app.routes.admin import admin_required
from app import db
from app.models import Member, User


def _build_members_query(access, alumni_only):
    query = Member.query.join(User, User.id == Member.user_id)
    if access == 'active':
        query = query.filter(User.is_active_account == True)
    elif access == 'no_access':
        query = query.filter(User.is_active_account == False)
    if alumni_only:
        query = query.filter(Member.is_alumni == True)
    return query


def members():
    access = request.args.get('access', 'all')
    if access not in ('all', 'active', 'no_access'):
        access = 'all'
    alumni_only = request.args.get('alumni', '') == '1'

    query = _build_members_query(access, alumni_only)
    page = request.args.get('page', 1, type=int)
    per_page = 25
    pagination = query.order_by(Member.id.desc()).paginate(
        page=page, per_page=per_page, error_out=False
    )

    total = query.count()
    active_count = Member.query.join(User, User.id == Member.user_id).filter(
        User.is_active_account == True
    ).count()
    no_access_count = Member.query.join(User, User.id == Member.user_id).filter(
        User.is_active_account == False
    ).count()
    alumni_count = Member.query.filter(Member.is_alumni == True).count()

    return render_template(
        'admin/members.html',
        members=pagination.items,
        pagination=pagination,
        access=access,
        alumni_only=alumni_only,
        total=total,
        active_count=active_count,
        no_access_count=no_access_count,
        alumni_count=alumni_count,
    )


def export_members():
    access = request.args.get('access', 'all')
    if access not in ('all', 'active', 'no_access'):
        access = 'all'
    alumni_only = request.args.get('alumni', '') == '1'

    query = _build_members_query(access, alumni_only)
    members = query.order_by(Member.id.desc()).all()

    import csv
    import io
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', 'Name', 'Email', 'Access', 'Alumni'])
    for m in members:
        user = m.user
        writer.writerow([
            m.id,
            getattr(m, 'full_name', '') or getattr(m, 'name', ''),
            getattr(user, 'email', '') if user else '',
            'Active' if (user and user.is_active_account) else 'No access',
            'Yes' if getattr(m, 'is_alumni', False) else 'No',
        ])
    response = make_response(output.getvalue())
    response.headers['Content-Type'] = 'text/csv'
    response.headers['Content-Disposition'] = 'attachment; filename=members.csv'
    return response
