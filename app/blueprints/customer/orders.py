"""Tindakan pembeli atas pesanan miliknya."""
from datetime import datetime, timezone

from flask import abort, flash, redirect, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import update

from app.extensions import db
from app.models.order import Order
from app.models.shipment import OrderShipment
from app.services.audit_logger import log_security_event
from app.services.order_deadlines import close_unpaid
from .routes import customer_bp, format_date, rupiah


def owned_order(number):
    return Order.query.filter_by(order_number=number, user_id=current_user.id).first_or_404()


def history():
    return redirect(url_for('customer.my_profile', _anchor='orders-section'))


@customer_bp.post('/orders/<number>/cancel')
@login_required
def cancel_order(number):
    order = owned_order(number)
    version = request.form.get('version', type=int)
    if (not order.transfer or order.transfer.state != 'awaiting'
            or version != order.transfer.version or len(order.payments) != 1
            or not close_unpaid(order.id, version, 'canceled', datetime.now(timezone.utc))):
        abort(409)
    log_security_event('CUSTOMER_ORDER_CANCELLED', 'SUCCESS', current_user.id, details=number)
    flash(f'Pesanan {number} dibatalkan. Tidak perlu melakukan transfer.', 'success')
    return history()


@customer_bp.post('/orders/<number>/received')
@login_required
def mark_received(number):
    order = owned_order(number)
    changed = db.session.execute(update(Order).where(
        Order.id == order.id, Order.user_id == current_user.id,
        Order.payment_status == 'paid', Order.stock_deducted_at.is_not(None),
        Order.fulfillment_status == 'shipped'
    ).values(fulfillment_status='completed'))
    if changed.rowcount != 1:
        db.session.rollback()
        abort(409)
    shipment = db.session.execute(update(OrderShipment).where(
        OrderShipment.order_id == order.id, OrderShipment.shipped_at.is_not(None),
        OrderShipment.completed_at.is_(None)
    ).values(completed_at=datetime.now(timezone.utc)))
    if shipment.rowcount != 1:
        db.session.rollback()
        abort(409)
    db.session.commit()
    log_security_event('CUSTOMER_ORDER_RECEIVED', 'SUCCESS', current_user.id, details=number)
    flash('Pesanan selesai. Sekarang kamu bisa memberi ulasan produk.', 'success')
    return history()


@customer_bp.get('/orders/<number>/invoice.pdf')
@login_required
def order_invoice(number):
    from app.services.invoice import make_invoice

    order = owned_order(number)
    if order.payment_status != 'paid' or order.paid_at is None:
        abort(409)
    response = send_file(make_invoice(order, format_date, rupiah), mimetype='application/pdf',
                         as_attachment=True, download_name=f'Invoice-{order.order_number}.pdf',
                         conditional=False)
    response.headers['Cache-Control'] = 'private, no-store'
    return response
