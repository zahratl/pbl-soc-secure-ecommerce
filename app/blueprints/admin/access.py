"""Pengaturan administrator hanya untuk pemilik yang ditentukan di server."""
import re

from email_validator import EmailNotValidError, validate_email
from flask import abort, current_app, flash, redirect, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from app.blueprints.auth.forms import PASSWORD_REGEX
from app.extensions import db, limiter
from app.models.user import User
from app.services.audit_logger import log_security_event
from .routes import admin_bp, admin_only


def is_owner():
    if current_user.role != 'admin' or not current_user.is_active:
        return False
    if current_app.config.get('LAPTOP'):
        owner = db.session.query(db.func.min(User.id)).filter_by(role='admin').scalar()
    else:
        owner = str(current_app.config.get('KURO_OWNER_ID') or '').strip()
        if not owner.isascii() or not owner.isdigit():
            return False
    return str(current_user.id) == str(owner)


def admin_page(selected=None):
    return redirect(url_for('admin.users_index', tab='admin', selected=selected))


def confirmed():
    if not is_owner():
        abort(403)
    if current_user.check_password(request.form.get('owner_password', '')):
        return True
    log_security_event(action='ADMIN_REAUTH_FAILED', status='FAILURE', user_id=current_user.id)
    flash('Kata sandi pemilik tidak sesuai. Tidak ada perubahan.', 'danger')
    return False


@admin_bp.post('/users/admin/create')
@admin_only
@limiter.limit('5 per minute')
def add_administrator():
    if not confirmed():
        return admin_page()
    name = request.form.get('name', '').strip()
    password = request.form.get('password', '')
    try:
        email = validate_email(request.form.get('email','').strip(), check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        flash('Email admin tidak valid.', 'warning')
        return admin_page()
    if len(email) > 120 or not 2 <= len(name) <= 100:
        flash('Periksa panjang nama dan email.', 'warning')
        return admin_page()
    if len(password) < 12 or not re.fullmatch(PASSWORD_REGEX, password) or password != request.form.get('repeat'):
        flash('Kata sandi baru dan konfirmasi harus sama serta memenuhi ketentuan.', 'warning')
        return admin_page()
    if User.query.filter(db.func.lower(User.email) == email).first():
        flash('Email sudah dipakai. Akun lama tetap sama.', 'warning')
        return admin_page()
    user = User(role='admin', is_active=True, name=name, email=email)
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash('Akun gagal dibuat. Periksa kembali email.', 'danger')
        return admin_page()
    log_security_event(action='ADMIN_CREATED', status='SUCCESS', user_id=current_user.id,
                       details=f'Admin ID {user.id}')
    flash('Admin baru berhasil ditambahkan.', 'success')
    return admin_page(user.id)


@admin_bp.post('/users/admin/<int:user_id>/status')
@admin_only
@limiter.limit('8 per minute')
def admin_status(user_id):
    if user_id == current_user.id:
        abort(403)
    if not confirmed():
        return admin_page(user_id)
    active = request.form.get('active')
    if active not in ('0', '1'):
        abort(400)
    # The active owner cannot be targeted here, so at least one admin remains.
    user = User.query.filter_by(id=user_id, role='admin').with_for_update().first_or_404()
    user.is_active = active == '1'
    db.session.commit()
    log_security_event(action='ADMIN_STATUS_CHANGED', status='SUCCESS', user_id=current_user.id,
                       details=f'Admin ID {user.id}, active={active}')
    flash('Akun admin diaktifkan.' if user.is_active else 'Akun admin dinonaktifkan.', 'success')
    return admin_page(user_id)
