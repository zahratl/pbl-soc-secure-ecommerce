"""Batas waktu bukti pertama. Batas disimpan dalam UTC di transaksi pembayaran."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import update

from app.extensions import db
from app.models.manual_transfer import ManualTransfer
from app.models.order import Order
from app.models.payment import PaymentTransaction
from app.services.audit_logger import log_security_event

WINDOW = timedelta(hours=24)


def deadline(order):
    if (not order.transfer or order.transfer.state != 'awaiting'
            or order.payment_status != 'pending' or len(order.payments) != 1):
        return None
    return order.payments[0].expires_at


def close_unpaid(oid, version, state, now):
    """Claim the same revision as an upload. Roll back all writes on conflict."""
    if state not in ('expired', 'canceled'):
        raise ValueError(state)
    payment = PaymentTransaction
    limit = (payment.expires_at <= now if state == 'expired' else
             (payment.expires_at.is_(None) | (payment.expires_at > now)))
    statements = [
        update(ManualTransfer).where(
            ManualTransfer.order_id == oid, ManualTransfer.version == version,
            ManualTransfer.state == 'awaiting', ManualTransfer.uploaded_at.is_(None),
            ManualTransfer.proof_digest.is_(None)
        ).values(state=state, version=version + 1),
        update(Order).where(
            Order.id == oid, Order.payment_status == 'pending', Order.paid_at.is_(None),
            Order.stock_deducted_at.is_(None), Order.fulfillment_status == 'unfulfilled'
        ).values(payment_status=state),
        update(payment).where(
            payment.order_id == oid, payment.payment_type == 'manual_transfer',
            payment.transaction_status == 'pending', limit
        ).values(transaction_status=state)
    ]
    for statement in statements:
        if db.session.execute(statement.execution_options(synchronize_session=False)).rowcount != 1:
            db.session.rollback()
            return False
    db.session.commit()
    return True


def expire_due(user_id=None):
    now = datetime.now(timezone.utc)
    query = db.session.query(Order.id, Order.order_number, ManualTransfer.version).select_from(
        Order
    ).join(ManualTransfer).join(PaymentTransaction, PaymentTransaction.order_id == Order.id).filter(
        Order.payment_status == 'pending', ManualTransfer.state == 'awaiting',
        PaymentTransaction.payment_type == 'manual_transfer',
        PaymentTransaction.transaction_status == 'pending', PaymentTransaction.expires_at <= now
    )
    if user_id is not None:
        query = query.filter(Order.user_id == user_id)
    count = 0
    for oid, number, version in query.all():
        if close_unpaid(oid, version, 'expired', now):
            log_security_event('MANUAL_ORDER_EXPIRED', 'SUCCESS', details=number)
            count += 1
    return count
