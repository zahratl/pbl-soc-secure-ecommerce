from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.exc import StaleDataError

from app.blueprints.cart.routes import StockUnavailable, synchronize_paid_stock, utc_now
from app.extensions import db
from app.models.manual_transfer import ManualTransfer
from app.services.audit_logger import log_security_event
from app.services.manual_transfer import proof_response
from app.models.order import Order
from .routes import _order_date, _rupiah, admin_bp, admin_only


@admin_bp.get('/transfers')
@admin_only
def transfers():
    state = request.args.get('state', 'review')
    if state not in ('all', 'review', 'approved', 'rejected', 'awaiting', 'expired', 'canceled'):
        abort(400)
    query = ManualTransfer.query.options(joinedload(ManualTransfer.order))
    number = request.args.get('number', '').strip()
    if number:
        query = query.join(Order).filter(Order.order_number == number)
    if state != 'all':
        query = query.filter(ManualTransfer.state == state)
    page = query.order_by(ManualTransfer.uploaded_at.desc(), ManualTransfer.order_id.desc()
                          ).paginate(per_page=15)
    return render_template('admin/transfers.html', page=page, state=state,
                           number=number, rupiah=_rupiah, date_text=_order_date)


@admin_bp.get('/transfers/<int:order_id>/proof')
@admin_only
def transfer_image(order_id):
    return proof_response(db.get_or_404(ManualTransfer, order_id))


@admin_bp.post('/transfers/<int:order_id>/decision')
@admin_only
def transfer_decision(order_id):
    action = request.form.get('action')
    reason = request.form.get('reason', '').strip()
    if action not in ('approve', 'reject'):
        abort(400)
    if action == 'reject' and not (1 <= len(reason) <= 400):
        flash('Isi alasan penolakan, maksimal 400 karakter.', 'warning')
        return redirect(url_for('admin.transfers'))

    transfer = db.get_or_404(ManualTransfer, order_id)
    order = transfer.order
    if (transfer.state != 'review' or not transfer.proof_digest
            or transfer.version != request.form.get('version', type=int)
            or order.payment_status != 'pending' or len(order.payments) != 1):
        abort(409)
    payment = order.payments[0]
    if payment.payment_type != 'manual_transfer' or payment.gross_amount != order.total:
        abort(409)

    approved = action == 'approve'
    transfer.state = 'approved' if approved else 'rejected'
    transfer.reason = None if approved else reason
    transfer.reviewed_at = utc_now()
    transfer.reviewer_id = current_user.id
    payment.transaction_status = transfer.state
    try:
        # Claim this revision before stock changes. One transaction covers both.
        db.session.flush()
        if approved:
            if not synchronize_paid_stock(order):
                raise StaleDataError()
            order.payment_status = 'paid'
            order.paid_at = payment.verified_at = payment.settled_at = transfer.reviewed_at
        db.session.commit()
    except StockUnavailable:
        db.session.rollback()
        flash('Stok tidak cukup. Bukti tetap menunggu verifikasi. Periksa stok sebelum menyetujui.', 'warning')
        return redirect(url_for('admin.transfers'))
    except StaleDataError:
        db.session.rollback()
        abort(409)

    log_security_event('PROOF_APPROVED' if approved else 'PROOF_REJECTED',
                       'SUCCESS', current_user.id, details=order.order_number)
    flash(f'{order.order_number} · ' + ('Pembayaran disetujui.' if approved else 'Bukti ditolak.'), 'success')
    return redirect(url_for('admin.transfers'))
