from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.extensions import db
from app.models.shipping_rates import ShippingRates, parse_rates
from app.services.audit_logger import log_security_event
from .routes import admin_bp, admin_only


@admin_bp.route('/shipping', methods=['GET', 'POST'])
@admin_only
def shipping():
    rates = db.session.get(ShippingRates, 1)
    version = rates.version if rates else 0
    if request.method == 'POST':
        if request.form.get('version', type=int) != version:
            flash('Tarif telah berubah. Periksa data terbaru sebelum menyimpan.', 'warning')
            return redirect(url_for('.shipping'))
        try:
            base, cities = parse_rates(request.form)
        except ValueError as exc:
            flash(str(exc), 'warning')
            return render_template('admin/shipping.html', version=version, base=request.form.get('base_fee'),
                                   rows=list(zip(request.form.getlist('city'), request.form.getlist('fee')))), 400
        if rates is None:
            rates = ShippingRates(id=1)
            db.session.add(rates)
        rates.base_fee, rates.cities = base, cities
        try:
            db.session.commit()
        except (IntegrityError, StaleDataError):
            db.session.rollback()
            flash('Admin lain sudah memperbarui ongkir. Periksa tarif terbaru.', 'warning')
        else:
            log_security_event(action='SHIPPING_RATES_UPDATED', status='SUCCESS',
                               user_id=current_user.id, username=current_user.email,
                               details=f'Tarif umum {base}, {len(cities)} kota')
            flash('Tarif disimpan. Nominal pesanan yang sudah dibuat tetap sama.', 'success')
        return redirect(url_for('.shipping'))
    return render_template('admin/shipping.html', version=version, base=rates.base_fee if rates else 0,
                           rows=sorted(rates.cities.items()) if rates else [])
