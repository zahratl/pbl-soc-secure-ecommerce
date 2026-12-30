import re
from datetime import datetime, timedelta, timezone

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.services.couriers import TRACKING
from app.models.order import Order
from app.models.shipment import OrderShipment
from app.services.audit_logger import log_security_event
from .routes import admin_bp, admin_only


WIB = timezone(timedelta(hours=7))



def format_order_date(value):
    if value is None:
        return '-'
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(WIB).strftime('%d/%m/%Y %H:%M WIB')


def format_order_price(amount):
    return 'Rp ' + f'{int(amount or 0):,}'.replace(',', '.')


def fulfillment_description(order):
    if order.payment_status in ('canceled', 'expired'):
        return 'Pesanan ditutup'
    if order.payment_status != 'paid':
        return 'Menunggu Pembayaran'
    if order.stock_deducted_at is None or order.fulfillment_status == 'stock_issue':
        return 'Perlu Cek Stok'
    return {
        'unfulfilled': 'Perlu Diproses',
        'processing': 'Sedang Dikemas',
        'shipped': 'Dikirim',
        'completed': 'Selesai'
    }.get(order.fulfillment_status, 'Belum Diproses')


@admin_bp.route('/orders/<string:order_number>', methods=['GET'])
@admin_only
def order_detail(order_number):
    if len(order_number) > 64:
        abort(404)

    order = Order.query.filter_by(order_number=order_number).first_or_404()
    shipment = OrderShipment.query.filter_by(order_id=order.id).first()
    payments = sorted(order.payments, key=lambda payment: payment.id or 0, reverse=True)

    return render_template(
        'admin/order_detail.html',
        order=order,
        shipment=shipment,
        payments=payments,
        fulfillment_label=fulfillment_description(order),
        format_date=format_order_date,
        rupiah=format_order_price,
        couriers=TRACKING
    )


@admin_bp.route('/orders/<string:order_number>/update', methods=['POST'])
@admin_only
def order_update(order_number):
    if not FlaskForm().validate_on_submit():
        abort(400)
    if len(order_number) > 64:
        abort(404)

    order = Order.query.filter_by(order_number=order_number).first_or_404()
    action = (request.form.get('action') or '').strip()
    target = url_for('admin.order_detail', order_number=order.order_number)
    transitions = {
        'processing': 'unfulfilled',
        'shipped': 'processing',
        'completed': 'shipped'
    }

    if action not in transitions:
        abort(400)

    if order.payment_status != 'paid' or order.stock_deducted_at is None or order.fulfillment_status == 'stock_issue':
        flash('Pesanan harus lunas dan stok harus tersinkronkan sebelum diproses.', 'warning')
        return redirect(target)

    previous_status = order.fulfillment_status
    expected_status = transitions[action]

    if previous_status != expected_status:
        flash('Urutan status tidak sesuai. Refresh halaman dan periksa kembali pesanan.', 'warning')
        return redirect(target)

    if action == 'shipped':
        courier = request.form.get('courier', '').strip()
        tracking = request.form.get('tracking_number', '').strip().upper()
        if courier not in TRACKING or not re.fullmatch(r'[A-Z0-9][A-Z0-9-]{4,39}', tracking) or tracking.startswith('KW-INT-'):
            flash('Pilih kurir dan masukkan nomor resi dari kurir (5–40 huruf, angka atau tanda hubung).', 'warning')
            return redirect(target)
        if OrderShipment.query.filter_by(courier=courier, tracking_number=tracking).first():
            flash('Resi ini sudah digunakan untuk pesanan lain. Periksa kembali.', 'warning')
            return redirect(target)
    notes = (request.form.get('notes') or '').strip() if action == 'shipped' else ''
    if len(notes) > 500:
        flash('Catatan pengiriman maksimal 500 karakter.', 'warning')
        return redirect(target)

    shipment = OrderShipment.query.filter_by(order_id=order.id).first()
    now = datetime.now(timezone.utc)

    try:
        result = db.session.execute(
            update(Order)
            .where(
                Order.id == order.id,
                Order.fulfillment_status == expected_status,
                Order.payment_status == 'paid',
                Order.stock_deducted_at.is_not(None)
            )
            .values(fulfillment_status=action)
            .execution_options(synchronize_session=False)
        )

        if result.rowcount != 1:
            db.session.rollback()
            flash('Status pesanan telah berubah. Silakan refresh halaman.', 'warning')
            return redirect(target)

        if shipment is None:
            shipment = OrderShipment(order_id=order.id)
            db.session.add(shipment)

        if action == 'processing':
            shipment.processing_at = shipment.processing_at or now

        elif action == 'shipped':
            shipment.courier = courier
            shipment.tracking_number = tracking
            shipment.notes = notes or None
            shipment.shipped_at = now

        elif action == 'completed':
            shipment.completed_at = now

        db.session.commit()

    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception(
            'Gagal memperbarui status pesanan %s',
            order.order_number
        )
        flash('Gagal menyimpan status pengiriman. Silakan coba lagi.', 'danger')
        return redirect(target)

    log_security_event(
        action='ORDER_STATUS_CHANGED',
        status='SUCCESS',
        user_id=current_user.id,
        username=current_user.email,
        details=(
            f'Order {order.order_number}: fulfillment_status '
            f'{previous_status} -> {action}'
        )
    )

    messages = {
        'processing': 'Pesanan berhasil masuk ke proses pengemasan.',
        'shipped': 'Kurir dan nomor resi tersimpan. Pesanan ditandai dikirim.',
        'completed': 'Pesanan berhasil ditandai selesai.'
    }

    current_app.logger.info(
        'Order %s fulfillment changed from %s to %s',
        order.order_number,
        previous_status,
        action
    )

    flash(messages[action], 'success')
    return redirect(target)