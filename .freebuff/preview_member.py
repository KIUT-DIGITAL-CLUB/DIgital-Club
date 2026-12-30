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
from app.models import Member, MemberNotification, MembershipPayment, NotificationBatch, RewardTransaction, SessionSchedule, SessionWeek, User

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

    extra_members = [
        ("Charles Alfa Mlahagwa", "Diploma in Computer Science", "Year 1", 952),
        ("Perfect Sebastian", "Bachelor of Computer Science", "Year 1", 670),
        ("Hassan Kamara", "Bachelor of Information Technology", "Year 2", 552),
        ("Nelson Chiduo", "Bachelor of Computer Science", "Graduate", 530),
        ("Yunus Siraju", "Bachelor of Computer Science", "Year 3", 530),
        ("Happiness Bashan Kinyunyu", "Bachelor of Computer Science", "Year 1", 470),
        ("Ephrahim Jacob", "Bachelor of Information Technology", "Year 1", 270),
        ("Neema Mushi", "Bachelor of Computer Science", "Year 2", 240),
        ("Joseph Mwakyusa", "Diploma in Information Technology", "Year 2", 180),
        ("Rehema Said", "Bachelor of Computer Science", "Year 1", 150),
        ("Daniel Mkapa", "Bachelor of Information Technology", "Year 3", 90),
        ("Zainab Ally", "Diploma in Computer Science", "Year 1", 60),
    ]
    for idx, (full_name, course, year, points) in enumerate(extra_members, start=2):
        extra_user = User(email=f"preview{idx}@preview.local", role="student", is_approved=True)
        extra_user.set_password("preview123")
        db.session.add(extra_user)
        db.session.flush()
        extra_member = Member(
            user_id=extra_user.id,
            full_name=full_name,
            member_id_number=f"DC-2026-{idx:04d}",
            course=course,
            year=year,
        )
        db.session.add(extra_member)
        db.session.flush()
        db.session.add(RewardTransaction(
            member_id=extra_member.id,
            points=points,
            transaction_type="manual",
            reason="Preview points",
            admin_id=admin.id,
        ))

    today = date.today()
    week_start = today - timedelta(days=today.weekday())
    week = SessionWeek(
        title="Week 01",
        week_start=week_start,
        week_end=week_start + timedelta(days=6),
        status="published",
        published_at=datetime.utcnow(),
        published_by=admin.id,
    )
    db.session.add(week)
    db.session.flush()
    session_samples = [
        (week_start, "10:00", "Introduction to Frontend Basics", "Web Development", "online", "https://meet.example.com/frontend", None, "completed"),
        (week_start + timedelta(days=1), "14:00", "HTML and CSS Layouts", "Web Development", "physical", None, "Computer Lab 2", "completed"),
        (today, "23:00", "JavaScript Fundamentals", "Programming", "online", "https://meet.example.com/js", None, "scheduled"),
        (today + timedelta(days=1), "14:00", "React Components", "Programming", "physical", None, "Tech Lab", "scheduled"),
        (today + timedelta(days=3), "10:00", "Introduction to Computer Networking", "Networking", "online", "https://meet.example.com/net", None, "scheduled"),
    ]
    for sess_date, start_time, topic, category, mode, link, location, status in session_samples:
        hour, minute = (int(part) for part in start_time.split(":"))
        db.session.add(SessionSchedule(
            week_id=week.id,
            session_date=sess_date,
            day_of_week=sess_date.weekday(),
            start_time=datetime.strptime(start_time, "%H:%M").time(),
            topic=topic,
            category=category,
            mode=mode,
            meeting_link=link,
            location=location,
            teaching_minutes=60,
            questions_minutes=15,
            instructor_user_id=admin.id,
            status=status,
            created_by=admin.id,
        ))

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

    samples = [
        ("Competition result published", "Your submission for Weekly Challenge 05 was ranked #2. 80 points were awarded.", False, 0),
        ("Session room changed", "Week 06 - React Fundamentals will now meet in Computer Lab 2 instead of the Tech Lab.", False, 1),
        ("Membership valid through 31 December", "Your 2026 membership payment has been recorded. Your digital ID remains active.", True, 3),
        ("Team request approved", "Byte Builders accepted your request to join the team.", True, 6),
        ("Warmup quiz published", "React Fundamentals Warmup is now available. Closes on 22 November at 18:00.", True, 9),
    ]
    for title, message, is_read, days_ago in samples:
        batch = NotificationBatch(
            sender_user_id=admin.id,
            title=title,
            message=message,
            audience_type='group',
            recipient_count=1,
        )
        db.session.add(batch)
        db.session.flush()
        db.session.add(MemberNotification(
            batch_id=batch.id,
            member_id=member.id,
            title=title,
            message=message,
            is_read=is_read,
            read_at=datetime.utcnow() if is_read else None,
            created_at=datetime.utcnow() - timedelta(days=days_ago),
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
