from flask import abort, flash, make_response, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.extensions import db
from app.models.cart import CartItem
from app.models.shipping_rates import shipping_fee
from app.models.manual_transfer import ManualTransfer
from app.models.order import Order, OrderItem
from app.services.audit_logger import log_security_event
from app.services.order_deadlines import WINDOW, deadline
from app.blueprints.customer.routes import format_date
from app.services.manual_transfer import destination, normalize_proof, proof_response, set_proof
from .routes import (cart_bp, checkout_items, current_address, date_as_utc, pending_fingerprint,
                     rupiah, selected_cart_ids, stage_order, utc_now)


def own_transfer(number):
    return ManualTransfer.query.join(Order).filter(
        Order.order_number == number, Order.user_id == current_user.id
    ).first_or_404()


@cart_bp.post('/transfer')
@login_required
def start_transfer():
    bank = destination()
    if not bank:
        abort(409, 'Transfer manual belum tersedia.')
    try:
        ids = selected_cart_ids(request.form.get('items'), required=True)
        items = checkout_items(ids, lock=True)
    except ValueError as exc:
        flash(str(exc), 'warning')
        return redirect(url_for('cart.view_cart'))

    address = current_address()
    total = sum(item['line_total'] for item in items) + shipping_fee(address)
    checkout_url = url_for('cart.checkout', items=','.join(map(str, ids)))
    if not address or request.form.get('total', type=int) != total:
        flash('Periksa kembali alamat dan total pesanan sebelum membayar.', 'warning')
        return redirect(checkout_url)

    # Do not start a second payment while Snap still owns these cart lines.
    active = Order.query.join(OrderItem).filter(
        Order.user_id == current_user.id,
        Order.payment_status.in_(['initiating', 'pending']),
        OrderItem.source_cart_item_id.in_(ids),
    ).with_for_update().first()
    if active:
        flash(f'Selesaikan pembayaran Midtrans {active.order_number} terlebih dahulu.', 'warning')
        return redirect(checkout_url)

    order, payment = stage_order(items, address, total, pending_fingerprint(items, total, address))
    order.payment_status = payment.transaction_status = 'pending'
    payment.payment_type = payment.selected_channel = 'manual_transfer'
    payment.bank = bank['bank']
    payment.expires_at = utc_now() + WINDOW
    db.session.add(ManualTransfer(order_id=order.id, **bank))
    for item in order.items:
        item.source_cart_item_id = None  # already removed, never touch a future cart
    removed = CartItem.query.filter(
        CartItem.user_id == current_user.id, CartItem.id.in_(ids)
    ).delete(synchronize_session=False)
    if removed != len(ids):
        db.session.rollback()
        abort(409)
    db.session.commit()
    log_security_event('MANUAL_ORDER_CREATED', 'SUCCESS', current_user.id,
                       details=order.order_number)
    return redirect(url_for('cart.transfer_detail', number=order.order_number))


@cart_bp.route('/transfer/<number>', methods=['GET', 'POST'])
@login_required
def transfer_detail(number):
    transfer = own_transfer(number)
    if request.method == 'GET':
        limit = date_as_utc(deadline(transfer.order))
        seconds = max(0, int((limit - utc_now()).total_seconds())) if limit else None
        response = make_response(render_template(
            'cart/transfer.html', transfer=transfer, order=transfer.order,
            rupiah=rupiah, format_date=format_date, remaining=seconds
        ))
        response.headers['Cache-Control'] = 'private, no-store'
        return response
    if (transfer.state not in ('awaiting', 'rejected')
            or transfer.order.payment_status != 'pending'
            or request.form.get('version', type=int) != transfer.version):
        abort(409)
    try:
        data = normalize_proof(request.files.get('proof'))
        set_proof(transfer, data)
        transfer.state = 'review'
        transfer.uploaded_at = utc_now()
        transfer.reviewer_id = transfer.reviewed_at = transfer.reason = None
        transfer.order.payments[0].transaction_status = 'review'
        db.session.commit()
        log_security_event('PROOF_UPLOADED', 'SUCCESS', current_user.id, details=number)
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), 'danger')
    except IntegrityError:
        db.session.rollback()
        flash('Bukti ini sudah digunakan. Periksa kembali file yang dipilih.', 'danger')
    except StaleDataError:
        db.session.rollback()
        abort(409)
    return redirect(url_for('cart.transfer_detail', number=number))


@cart_bp.get('/transfer/<number>/proof')
@login_required
def transfer_image(number):
    return proof_response(own_transfer(number))
