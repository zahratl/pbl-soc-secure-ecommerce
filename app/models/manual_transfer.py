"""One private proof and one review state per manual order."""
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import deferred

from app.extensions import db


class ManualTransfer(db.Model):
    __tablename__ = 'manual_transfers'

    order_id = db.Column(db.Integer, db.ForeignKey('orders.id'), primary_key=True)
    order = db.relationship('Order', backref=db.backref('transfer', uselist=False))
    bank = db.Column(db.String(30), nullable=False)
    account_number = db.Column(db.String(40), nullable=False)
    holder = db.Column(db.String(120), nullable=False)
    state = db.Column(db.String(20), nullable=False, default='awaiting')
    version = db.Column(db.Integer, nullable=False)
    proof_enc = deferred(db.Column(db.Text().with_variant(MEDIUMTEXT(), 'mysql', 'mariadb')))
    proof_digest = db.Column(db.String(64), unique=True)
    uploaded_at = db.Column(db.DateTime(timezone=True))
    reviewed_at = db.Column(db.DateTime(timezone=True))
    reviewer_id = db.Column(db.Integer, db.ForeignKey('users.id'))
    reason = db.Column(db.String(400))

    __mapper_args__ = {'version_id_col': version}
    __table_args__ = (db.Index('ix_transfer_queue', 'state', 'uploaded_at'),)

    @property
    def label(self):
        return {
            'awaiting': 'Menunggu bukti bayar',
            'review': 'Menunggu verifikasi',
            'rejected': 'Bukti ditolak',
            'approved': 'Lunas',
            'expired': 'Kedaluwarsa',
            'canceled': 'Dibatalkan',
        }[self.state]
