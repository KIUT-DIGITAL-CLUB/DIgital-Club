"""Temporary local preview server for the member dashboard.

Uses a throw-away SQLite database in the system temp folder and a dev login
route. Do not deploy this file.
"""
import os
import sys
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

DB_FILE = os.path.join(tempfile.gettempdir(), "digital_club_preview_member.db")
if os.path.exists(DB_FILE):
    os.remove(DB_FILE)
os.environ["DATABASE_URL"] = "sqlite:///" + DB_FILE.replace("\\", "/")
os.environ["SECRET_KEY"] = "preview-only-secret"

from flask import redirect, url_for
from flask_login import login_user

from app import create_app, db
from app.models import Member, MembershipPayment, RewardTransaction, User

app = create_app()

with app.app_context():
    db.create_all()
    admin = User(email="admin@preview.local", role="admin", is_approved=True, is_super_admin=True)
    admin.set_password("preview123")
    member_user = User(email="member@preview.local", role="student", is_approved=True)
    member_user.set_password("preview123")
    db.session.add_all([admin, member_user])
    db.session.commit()

    member = Member(
        user_id=member_user.id,
        full_name="Amina Juma",
        member_id_number="DC-2026-0001",
        course="Bachelor of Computer Science",
        year="Year 2",
        phone="0712345678",
    )
    db.session.add(member)
    db.session.commit()

    today = date.today()
    db.session.add(MembershipPayment(
        member_id=member.id,
        amount=10000,
        payment_date=today,
        start_date=today,
        end_date=today + timedelta(days=365),
        payment_method="cash",
        recorded_by=admin.id,
    ))
    db.session.add(RewardTransaction(
        member_id=member.id,
        points=120,
        transaction_type="manual",
        reason="Preview points",
        admin_id=admin.id,
    ))
    db.session.commit()

    member_user_id = member_user.id
    admin_user_id = admin.id


@app.route("/__preview_member")
def preview_member_login():
    user = db.session.get(User, member_user_id)
    login_user(user)
    return redirect(url_for("member.dashboard"))


@app.route("/__preview_admin")
def preview_admin_login():
    user = db.session.get(User, admin_user_id)
    login_user(user)
    return redirect(url_for("admin.dashboard"))


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5052, debug=False)
