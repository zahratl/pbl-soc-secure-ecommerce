import csv
import io
import json
import re
import uuid
from datetime import date, timedelta, timezone
from functools import wraps
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from flask import (
    Blueprint, abort, current_app, flash, make_response,
    redirect, render_template, request, url_for
)
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models.customer_address import CustomerAddress
from app.models.customer_profile import CustomerProfile
from app.models.order import Order, OrderItem
from app.models.payment import PaymentTransaction
from app.models.manual_transfer import ManualTransfer
from app.models.product import Product, ProductVariant
from app.models.user import User
from app.services.audit_logger import log_security_event
from app.services.customer_encryption_reader import read_customer_private
from .forms import ProductForm, SIZES, parse_variants


admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


@admin_bp.context_processor
def verification_queue():
    return {'awaiting_review_count': ManualTransfer.query.filter_by(state='review').count()}


@admin_bp.route('/dashboard')
@login_required
def dashboard():
    if current_user.role != 'admin':
        log_security_event(
            action='UNAUTHORIZED_ADMIN_DASHBOARD_ACCESS',
            status='FAILURE',
            user_id=current_user.id,
            username=current_user.email,
            details='Customer attempted to view admin dashboard directly.'
        )
        flash('Akses ditolak. Anda tidak memiliki hak akses administrator.', 'danger')
        return redirect(url_for('shop.index'))

    customer_count = User.query.filter_by(role='customer').count()
    published_products = Product.query.filter_by(status='published').all()
    catalog_count = len(published_products)
    catalog_safe = sum(bool(p.variants) and not p.low_stock_variants for p in published_products)
    catalog_low = sum(bool(p.low_stock_variants) for p in published_products)

    return render_template(
        'admin/dashboard.html',
        customer_count=customer_count,
        catalog_count=catalog_count,
        catalog_safe=catalog_safe,
        catalog_low=catalog_low
    )


def admin_only(view):
    @wraps(view)
    @login_required
    def secured(*args, **kwargs):
        if current_user.role != 'admin':
            abort(403)
        return view(*args, **kwargs)
    return secured


@admin_bp.route('/store-preview')
@admin_only
def store_preview():
    page = request.args.get('page', 'home')
    if page not in ('home', 'all'):
        abort(400)
    endpoint = 'shop.catalog_all' if page == 'all' else 'shop.index'
    return redirect(url_for(endpoint))


def _rupiah(amount):
    return 'Rp ' + f'{int(amount or 0):,}'.replace(',', '.')


def _order_date(value):
    if value is None:
        return '-'
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone(timedelta(hours=7))).strftime('%d/%m/%Y %H:%M WIB')


def _order_payment_view(order):
    if order.payment_status == 'pending' and order.transfer:
        return order.transfer.label, 'failed' if order.transfer.state == 'rejected' else 'pending'
    states = {
        'initiating': ('Membuat Pembayaran', 'pending'),
        'pending': ('Menunggu Pembayaran', 'pending'),
        'paid': ('Lunas', 'success'),
        'token_error': ('Gagal Membuat Token', 'failed'),
        'expired': ('Kedaluwarsa', 'failed'),
        'canceled': ('Dibatalkan', 'failed'),
        'cancelled': ('Dibatalkan', 'failed'),
        'failed': ('Gagal', 'failed'),
        'refunded': ('Refund', 'neutral'),
        'partial_refund': ('Refund Sebagian', 'neutral')
    }
    return states.get(order.payment_status, (order.payment_status or 'Tidak Diketahui', 'neutral'))


def _order_fulfillment_view(order):
    if order.payment_status in ('expired', 'canceled'):
        return 'Pesanan ditutup', 'neutral'
    if order.fulfillment_status == 'processing':
        return 'Sedang Dikemas', 'progress'
    if order.fulfillment_status == 'shipped':
        return 'Dikirim', 'progress'
    if order.fulfillment_status == 'completed':
        return 'Selesai', 'success'
    if order.fulfillment_status == 'stock_issue':
        return 'Perlu Cek Stok', 'failed'
    if order.payment_status == 'paid':
        return ('Perlu Diproses', 'progress') if order.stock_deducted_at is not None else ('Menunggu Sinkronisasi Stok', 'pending')
    return 'Belum Diproses', 'neutral'


def _payment_method_view(payment):
    names = {
        'manual_transfer': 'Transfer manual',
        'bank_transfer': 'Bank Virtual Account',
        'gopay': 'GoPay',
        'qris': 'QRIS',
        'other_qris': 'QRIS',
        'bca_va': 'BCA Virtual Account',
        'bni_va': 'BNI Virtual Account',
        'bri_va': 'BRI Virtual Account'
    }
    method = names.get(
        payment.payment_type,
        payment.payment_type or names.get(payment.selected_channel, payment.selected_channel or 'Belum Dipilih')
    )
    return f'{method} ({payment.bank.upper()})' if payment.bank else method


def _payment_transaction_view(payment):
    if payment.transaction_status == 'capture' and payment.fraud_status not in (None, '', 'accept'):
        return 'Capture (Perlu Verifikasi)', 'pending'
    statuses = {
        'initiating': ('Membuat Pembayaran', 'pending'),
        'pending': ('Pending', 'pending'),
        'review': ('Menunggu verifikasi', 'pending'),
        'approved': ('Disetujui', 'success'),
        'rejected': ('Bukti ditolak', 'failed'),
        'settlement': ('Settlement', 'success'),
        'capture': ('Capture', 'success'),
        'authorize': ('Authorize', 'pending'),
        'token_error': ('Token Error', 'failed'),
        'deny': ('Ditolak', 'failed'),
        'failure': ('Gagal', 'failed'),
        'expired': ('Kedaluwarsa', 'failed'),
        'canceled': ('Dibatalkan', 'failed'),
        'expire': ('Kedaluwarsa', 'failed'),
        'cancel': ('Dibatalkan', 'failed'),
        'refund': ('Refund', 'neutral'),
        'partial_refund': ('Refund Sebagian', 'neutral')
    }
    return statuses.get(payment.transaction_status, (payment.transaction_status or 'Tidak Diketahui', 'neutral'))


@admin_bp.route('/orders', methods=['GET'])
@admin_only
def orders_index():
    view = request.args.get('view', 'orders')
    search = request.args.get('q', '').strip()[:100]
    status = request.args.get('status', '')

    filters = {
        'orders': [
            ('', 'Semua Status'),
            ('pending_payment', 'Menunggu Pembayaran'),
            ('processing', 'Perlu Diproses'),
            ('packing', 'Sedang Dikemas'),
            ('shipped', 'Dikirim'),
            ('completed', 'Selesai'),
            ('cancelled', 'Dibatalkan'),
            ('stock_issue', 'Perlu Cek Stok')
        ],
        'transactions': [
            ('', 'Semua Status'),
            ('initiating', 'Membuat Pembayaran'),
            ('pending', 'Pending'),
            ('review', 'Menunggu verifikasi'),
            ('rejected', 'Bukti ditolak'),
            ('approved', 'Disetujui'),
            ('settlement', 'Settlement'),
            ('capture', 'Capture'),
            ('token_error', 'Token Error'),
            ('deny', 'Ditolak'),
            ('failure', 'Gagal'),
            ('expire', 'Kedaluwarsa'),
            ('cancel', 'Dibatalkan'),
            ('refund', 'Refund'),
            ('partial_refund', 'Refund Sebagian')
        ]
    }

    if view not in filters or status not in {value for value, _ in filters[view]}:
        abort(400)

    all_orders = Order.query.options(selectinload(Order.transfer)).order_by(Order.id.desc()).all()
    all_transactions = PaymentTransaction.query.order_by(PaymentTransaction.id.desc()).all()

    metrics = [
        {
            'label': 'Total Pesanan',
            'value': len(all_orders),
            'icon': 'bi-bag',
            'description': 'Seluruh pesanan pelanggan',
            'important': False
        },
        {
            'label': 'Menunggu Pembayaran',
            'value': sum(order.payment_status in ('initiating', 'pending') for order in all_orders),
            'icon': 'bi-clock-history',
            'description': 'Pembayaran belum dikonfirmasi',
            'important': True
        },
        {
            'label': 'Perlu Diproses',
            'value': sum(
                order.payment_status == 'paid'
                and order.stock_deducted_at is not None
                and order.fulfillment_status == 'unfulfilled'
                for order in all_orders
            ),
            'icon': 'bi-box-seam',
            'description': 'Pesanan siap disiapkan',
            'important': False
        },
        {
            'label': 'Pembayaran Berhasil',
            'value': sum(order.payment_status == 'paid' for order in all_orders),
            'icon': 'bi-check-circle',
            'description': 'Pesanan lunas terverifikasi',
            'important': False
        }
    ]

    orders = []
    for order in all_orders:
        if status == 'pending_payment' and order.payment_status not in ('initiating', 'pending'):
            continue
        if status == 'processing' and not (
            order.payment_status == 'paid'
            and order.stock_deducted_at is not None
            and order.fulfillment_status == 'unfulfilled'
        ):
            continue
        if status == 'packing' and order.fulfillment_status != 'processing':
            continue
        if status in ('shipped', 'completed') and order.fulfillment_status != status:
            continue
        if status == 'cancelled' and order.payment_status not in ('canceled', 'cancelled', 'expired', 'failed'):
            continue
        if status == 'stock_issue' and order.fulfillment_status != 'stock_issue' and not (
            order.payment_status == 'paid' and order.stock_deducted_at is None
        ):
            continue

        order_name = read_customer_private(order, 'customer_name') or ''
        order_email = read_customer_private(order, 'customer_email') or ''
        if search.casefold() not in f'{order.order_number} {order_name} {order_email}'.casefold():
            continue

        payment_label, payment_style = _order_payment_view(order)
        fulfillment_label, fulfillment_style = _order_fulfillment_view(order)
        orders.append({
            'number': order.order_number,
            'created_at_text': _order_date(order.created_at),
            'customer_name': order_name,
            'customer_email': order_email,
            'item_count': sum(item.quantity for item in order.items),
            'total_text': _rupiah(order.total),
            'payment_label': payment_label,
            'payment_style': payment_style,
            'fulfillment_label': fulfillment_label,
            'fulfillment_style': fulfillment_style
        })

    transactions = []
    for payment in all_transactions:
        order = payment.order
        matching_states = {'expire': ('expire', 'expired'), 'cancel': ('cancel', 'canceled')}
        if status and payment.transaction_status not in matching_states.get(status, (status,)):
            continue
        order_email = read_customer_private(order, 'customer_email') or ''
        transaction_id = payment.midtrans_transaction_id or f'LOCAL-{payment.id}'
        if search.casefold() not in f'{transaction_id} {order.order_number} {order_email}'.casefold():
            continue

        status_label, status_style = _payment_transaction_view(payment)
        transactions.append({
            'transaction_id': transaction_id,
            'order_number': order.order_number,
            'created_at_text': _order_date(payment.created_at),
            'method': _payment_method_view(payment),
            'amount_text': _rupiah(payment.gross_amount),
            'status_label': status_label,
            'status_style': status_style
        })

    return render_template(
        'admin/order_list.html',
        view=view,
        search=search,
        status=status,
        status_options=filters[view],
        orders=orders if view == 'orders' else [],
        transactions=transactions if view == 'transactions' else [],
        order_count=len(all_orders),
        transaction_count=len(all_transactions),
        metrics=metrics
    )


def _product_colors(product):
    if not product:
        return []
    groups = {}
    for variant in product.variants:
        key = (variant.color_name, variant.color_hex)
        groups.setdefault(key, {'name': variant.color_name, 'hex': variant.color_hex, 'sizes': []})
        groups[key]['sizes'].append({
            'size': variant.size,
            'stock': variant.stock,
            'minimum_stock': variant.minimum_stock
        })
    return list(groups.values())


def _remove_photos(paths):
    folder = (Path(current_app.static_folder) / 'uploads' / 'products').resolve()
    for path in paths:
        if not path.startswith('uploads/products/'):
            continue
        target = (folder / Path(path).name).resolve()
        if target.parent == folder:
            target.unlink(missing_ok=True)


def _store_photos(files):
    folder = Path(current_app.static_folder) / 'uploads' / 'products'
    folder.mkdir(parents=True, exist_ok=True)
    paths = []

    try:
        for file in files:
            if not file or not file.filename:
                continue
            data = file.read(4 * 1024 * 1024 + 1)
            if not data or len(data) > 4 * 1024 * 1024:
                raise ValueError('Setiap foto maksimal 4 MB.')

            with Image.open(io.BytesIO(data)) as source:
                if source.format not in ('JPEG', 'PNG', 'WEBP'):
                    raise ValueError('Hanya foto JPG, PNG atau WebP yang diterima.')
                if source.width * source.height > 20_000_000:
                    raise ValueError('Resolusi foto terlalu besar.')
                image = ImageOps.exif_transpose(source).convert('RGB')
                filename = f'{uuid.uuid4().hex}.webp'
                image.save(folder / filename, 'WEBP', quality=85)
                paths.append(f'uploads/products/{filename}')

    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        _remove_photos(paths)
        raise

    return paths



def _normalized_color(name):
    return str(name or '').strip().casefold()


def _photo_color_assignments(product, submitted=False):
    """Map existing photos to colors; a blank value means unassigned/general."""
    photos = list(product.images or []) if product else []
    saved = product.color_images if product and isinstance(product.color_images, dict) else {}
    mapping = {}
    for color, paths in saved.items():
        if isinstance(paths, list):
            for path in paths:
                if path in photos and path not in mapping:
                    mapping[path] = color
    if submitted:
        for index, path in enumerate(photos):
            field = f'photo_color_{index}'
            if field in request.form:
                mapping[path] = request.form.get(field, '').strip()
    return mapping


def _parse_color_uploads(available_colors):
    """Read dynamic upload fields declared by the admin product form."""
    raw = request.form.get('color_photo_manifest', '[]')
    try:
        manifest = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('Data upload foto warna tidak valid.') from exc

    if not isinstance(manifest, list) or len(manifest) > 60:
        raise ValueError('Data upload foto warna tidak valid.')

    seen_fields = set()
    uploads = []
    for entry in manifest:
        if not isinstance(entry, dict):
            raise ValueError('Data upload foto warna tidak valid.')
        color = _normalized_color(entry.get('color'))
        field = entry.get('input', '')
        if not isinstance(field, str) or not re.fullmatch(r'color_photos_[0-9]{1,3}', field):
            raise ValueError('Nama field upload foto tidak valid.')
        if field in seen_fields:
            raise ValueError('Form upload foto warna terduplikasi.')
        seen_fields.add(field)
        files = [file for file in request.files.getlist(field) if file and file.filename]
        if not files:
            continue
        if color not in available_colors:
            raise ValueError('Warna foto harus memiliki varian ukuran aktif.')
        uploads.append((color, files))

    return uploads


def _build_color_photo_map(retained, assignments, colors, new_by_color):
    """Build mapping only from retained/newly uploaded photos of this product."""
    mapping = {name: [] for name in colors}
    for path in retained:
        name = _normalized_color(assignments.get(path))
        if name in mapping:
            mapping[name].append(path)
    for name, paths in new_by_color.items():
        if name in mapping:
            mapping[name].extend(paths)
    return {name: paths for name, paths in mapping.items() if paths}

def _product_form_page(form, product=None, status=200):
    try:
        raw = json.loads(form.variants_payload.data or '[]')
        if not isinstance(raw, list):
            raw = []
    except (ValueError, TypeError):
        raw = []

    if raw:
        groups = {}
        for variant in raw:
            if not isinstance(variant, dict):
                continue
            key = (variant.get('color_name', ''), variant.get('color_hex', '#333333'))
            groups.setdefault(key, {'name': key[0], 'hex': key[1], 'sizes': []})
            groups[key]['sizes'].append({
                'size': variant.get('size'),
                'stock': variant.get('stock', 0),
                'minimum_stock': variant.get('minimum_stock', 5)
            })
        colors = list(groups.values())
    else:
        colors = _product_colors(product)

    return render_template(
        'admin/product_form.html',
        form=form,
        product=product,
        colors=colors,
        sizes=SIZES,
        photo_color_assignments=_photo_color_assignments(product, submitted=request.method == 'POST')
    ), status


@admin_bp.route('/products')
@admin_only
def products():
    all_products = Product.query.order_by(Product.id.desc()).all()
    q = request.args.get('q', '').strip().casefold()
    category = request.args.get('category', '')
    status = request.args.get('status', '')

    shown = [
        product for product in all_products
        if (not q or q in f'{product.name} {product.sku} {product.subcategory}'.casefold())
        and (not category or product.category == category)
        and (not status or product.status == status)
    ]
    critical = [(product, variant) for product in all_products for variant in product.low_stock_variants]

    return render_template(
        'admin/product_list.html',
        products=shown,
        count=len(all_products),
        safe_count=sum(bool(p.variants) and not p.low_stock_variants for p in all_products),
        low_count=sum(bool(p.low_stock_variants) for p in all_products),
        unit_count=sum(p.total_stock for p in all_products),
        alerts=critical[:3],
        alert_count=len(critical),
        q=q,
        category=category,
        status=status,
        csrf_form=FlaskForm()
    )


@admin_bp.route('/products/create', methods=['GET', 'POST'])
@admin_only
def product_create():
    form = ProductForm()
    if form.validate_on_submit():
        return _save_product(form)
    if request.method == 'POST':
        flash('Periksa kembali data produk dan token keamanan form.', 'danger')
    return _product_form_page(form)


@admin_bp.route('/products/<int:product_id>/edit', methods=['GET', 'POST'])
@admin_only
def product_edit(product_id):
    product = db.get_or_404(Product, product_id)
    form = ProductForm(obj=product)
    if form.validate_on_submit():
        return _save_product(form, product)
    if request.method == 'POST':
        flash('Data produk belum valid.', 'danger')
    return _product_form_page(form, product)


def _save_product(form, product=None):
    is_new = product is None
    variants, error = parse_variants(form.variants_payload.data)
    intent = request.form.get('intent', 'draft')

    if intent not in ('draft', 'published'):
        abort(400)
    if error:
        flash(error, 'danger')
        return _product_form_page(form, product, 400)
    if intent == 'published' and not variants:
        flash('Tambahkan minimal satu varian ukuran sebelum publish.', 'danger')
        return _product_form_page(form, product, 400)

    sku = form.sku.data.strip().upper()
    duplicate = Product.query.filter_by(sku=sku).first()
    if duplicate and (product is None or duplicate.id != product.id):
        flash('SKU sudah dipakai produk lain.', 'danger')
        return _product_form_page(form, product, 400)

    color_names = {}
    for variant in variants:
        key = _normalized_color(variant['color_name'])
        color_names[key] = variant['color_name']

    old_photos = list(product.images or []) if product else []
    selected_for_delete = set(request.form.getlist('remove_image')) & set(old_photos)
    retained = [photo for photo in old_photos if photo not in selected_for_delete]
    general_files = [file for file in request.files.getlist('photos') if file and file.filename]

    try:
        color_uploads = _parse_color_uploads(color_names)
    except ValueError as exc:
        flash(str(exc), 'danger')
        return _product_form_page(form, product, 400)

    photo_count = len(retained) + len(general_files) + sum(len(files) for _, files in color_uploads)
    if photo_count > 5:
        flash('Total foto produk maksimal lima, termasuk foto tiap warna.', 'danger')
        return _product_form_page(form, product, 400)

    assignments = _photo_color_assignments(product, submitted=True)
    for photo in retained:
        assigned = _normalized_color(assignments.get(photo))
        if assigned and assigned not in color_names:
            flash('Warna foto yang dipilih tidak tersedia dalam varian aktif.', 'danger')
            return _product_form_page(form, product, 400)

    new_photos = []
    new_general = []
    new_by_color = {}
    try:
        new_general = _store_photos(general_files)
        new_photos.extend(new_general)
        for color, files in color_uploads:
            stored = _store_photos(files)
            new_photos.extend(stored)
            new_by_color.setdefault(color, []).extend(stored)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        _remove_photos(new_photos)
        flash(f'Gagal mengunggah foto: {exc}', 'danger')
        return _product_form_page(form, product, 400)

    photos = retained + new_general + [path for paths in new_by_color.values() for path in paths]
    if request.form.get('replace_main') and new_general:
        photos = new_general + retained + [path for paths in new_by_color.values() for path in paths]

    if intent == 'published' and (not photos or form.price.data <= 0):
        _remove_photos(new_photos)
        flash('Produk live harus memiliki foto dan harga jual lebih dari nol.', 'danger')
        return _product_form_page(form, product, 400)

    color_map = _build_color_photo_map(retained, assignments, color_names, new_by_color)

    if product is None:
        product = Product()
        db.session.add(product)

    for key in ('name', 'category', 'subcategory', 'collection_label', 'price', 'description', 'care_title', 'care_text', 'featured'):
        setattr(product, key, getattr(form, key).data)

    product.sku = sku
    product.status = intent
    product.images = photos
    product.color_images = color_map

    existing = {(variant.color_name.casefold(), variant.size): variant for variant in product.variants}
    for item in variants:
        key = (item['color_name'].casefold(), item['size'])
        variant = existing.pop(key, None)
        if variant is None:
            product.variants.append(ProductVariant(**item))
        else:
            for field, value in item.items():
                setattr(variant, field, value)

    # Do not invalidate a checked-out variant before the payment decision.
    if existing:
        with db.session.no_autoflush:
            reserved = OrderItem.query.join(Order).filter(
                OrderItem.variant_id.in_([v.id for v in existing.values()]),
                Order.payment_status.in_(['initiating', 'pending'])
            ).first()
        if reserved:
            db.session.rollback()
            _remove_photos(new_photos)
            flash('Varian masih dipakai pesanan yang menunggu pembayaran. Pertahankan warna dan ukurannya.', 'warning')
            return redirect(url_for('admin.product_edit', product_id=product.id))
    for obsolete in existing.values():
        product.variants.remove(obsolete)

    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        _remove_photos(new_photos)
        flash('Produk gagal disimpan. Periksa SKU, data varian, dan database.', 'danger')
        return _product_form_page(form, product, 400)

    log_security_event(
        action='PRODUCT_CREATED' if is_new else 'PRODUCT_UPDATED',
        status='SUCCESS',
        user_id=current_user.id,
        username=current_user.email,
        details=f'Product ID {product.id}, SKU {product.sku}, status={product.status}, variants={len(product.variants)}'
    )

    _remove_photos(selected_for_delete)
    flash('Produk berhasil disimpan.', 'success')
    return redirect(url_for('admin.products'))


@admin_bp.route('/products/<int:product_id>/stock', methods=['GET', 'POST'])
@admin_only
def product_stock(product_id):
    product = db.get_or_404(Product, product_id)
    csrf_form = FlaskForm()

    if request.method == 'POST':
        if not csrf_form.validate_on_submit():
            flash('Token keamanan tidak valid.', 'danger')
        else:
            amounts = {}
            for variant in product.variants:
                raw = request.form.get(f'add_{variant.id}', '0')
                if not raw.isdigit() or len(raw) > 6:
                    flash('Jumlah restock harus angka 0 sampai 999999.', 'danger')
                    break
                amounts[variant.id] = int(raw)
            else:
                total_added = sum(amounts.values())
                updated_variants = sum(value > 0 for value in amounts.values())
                if total_added == 0:
                    flash('Isi minimal satu jumlah restock.', 'warning')
                else:
                    for variant in product.variants:
                        variant.stock += amounts[variant.id]
                    db.session.commit()

                    log_security_event(
                        action='PRODUCT_STOCK_UPDATED',
                        status='SUCCESS',
                        user_id=current_user.id,
                        username=current_user.email,
                        details=f'Product ID {product.id}, SKU {product.sku}, added_units={total_added}, variants_updated={updated_variants}'
                    )
                    flash('Stok berhasil ditambahkan.', 'success')
                    return redirect(url_for('admin.products'))

    return render_template('admin/product_stock.html', product=product, csrf_form=csrf_form)


@admin_bp.route('/products/<int:product_id>/delete', methods=['POST'])
@admin_only
def product_delete(product_id):
    if not FlaskForm().validate_on_submit():
        abort(400)

    product = db.get_or_404(Product, product_id)
    linked = OrderItem.query.join(Order).filter(
        OrderItem.product_id == product.id,
        Order.payment_status.notin_(['canceled', 'expired', 'failed', 'token_error'])
    ).first()
    if linked:
        flash('Produk masih terhubung ke pesanan. Simpan sebagai draft untuk menariknya dari katalog dan menjaga riwayat.', 'warning')
        return redirect(url_for('admin.products'))
    product_sku = product.sku
    photos = list(product.images or [])
    db.session.delete(product)
    db.session.commit()

    log_security_event(
        action='PRODUCT_DELETED',
        status='SUCCESS',
        user_id=current_user.id,
        username=current_user.email,
        details=f'Product ID {product_id}, SKU {product_sku}'
    )

    _remove_photos(photos)
    flash('Produk berhasil dihapus.', 'success')
    return redirect(url_for('admin.products'))


def _account_verified(user):
    return getattr(user, 'email_verified', None)


def _customer_rows():
    users = User.query.filter_by(role='customer').order_by(User.id.desc()).all()
    result = []

    for user in users:
        profile = db.session.get(CustomerProfile, user.id)
        result.append({
            'id': user.id,
            'name': (profile.display_name if profile else None) or user.name or user.email.split('@')[0],
            'email': user.email,
            'phone': read_customer_private(profile, 'phone') if profile else None,
            'gender': profile.gender if profile else None,
            'birth_date': read_customer_private(profile, 'birth_date') if profile else None,
            'avatar': profile.avatar_filename if profile else None,
            'verified': _account_verified(user),
            'active': bool(user.is_active)
        })
    return result


def _admin_rows():
    users = User.query.filter_by(role='admin').order_by(User.id.desc()).all()
    return [
        {
            'id': user.id,
            'name': user.name or user.email,
            'email': user.email,
            'active': bool(user.is_active),
            'created_at': user.created_at.strftime('%d/%m/%Y') if user.created_at else '-',
            'role': 'admin'
        }
        for user in users
    ]


@admin_bp.route('/users')
@admin_only
def users_index():
    tab = request.args.get('tab', 'customer')
    q = request.args.get('q', '').strip().casefold()[:100]
    status = request.args.get('status', '')
    gender = request.args.get('gender', '')
    sort = request.args.get('sort', 'newest')

    if tab not in ('customer', 'admin') or sort not in ('newest', 'oldest', 'name'):
        abort(400)
    if status not in ('', 'verified', 'unverified') or gender not in ('', 'men', 'women', 'other'):
        abort(400)

    all_users = _admin_rows() if tab == 'admin' else _customer_rows()
    rows = []

    for item in all_users:
        searchable = f"{item['name']} {item['email']} {item.get('phone') or ''}".casefold()
        if q and q not in searchable:
            continue
        if tab == 'customer':
            if status == 'verified' and item['verified'] is not True:
                continue
            if status == 'unverified' and item['verified'] is not False:
                continue
            if gender and item['gender'] != gender:
                continue
        rows.append(item)

    if sort == 'oldest':
        rows.reverse()
    elif sort == 'name':
        rows.sort(key=lambda item: item['name'].casefold())

    selected_id = request.args.get('selected', type=int)
    selected = next((item for item in rows if item['id'] == selected_id), None)
    if selected is None and rows:
        selected = rows[0]

    transacting_customers = 0
    saved_addresses = 0
    if tab == 'customer':
        transacting_customers = (
            db.session.query(db.func.count(db.distinct(Order.user_id)))
            .join(User, Order.user_id == User.id)
            .filter(User.role == 'customer', Order.payment_status == 'paid')
            .scalar() or 0
        )
        saved_addresses = (
            db.session.query(db.func.count(CustomerAddress.user_id))
            .join(User, CustomerAddress.user_id == User.id)
            .filter(User.role == 'customer')
            .scalar() or 0
        )

    return render_template(
        'admin/user_list.html',
        can_manage_admin=tab == 'admin' and access.is_owner(),
        tab=tab,
        rows=rows,
        selected=selected,
        total_users=len(all_users) if tab == 'customer' else 0,
        verified_users=sum(item['verified'] is True for item in all_users) if tab == 'customer' else 0,
        admin_total=len(all_users) if tab == 'admin' else 0,
        admin_active=sum(item['active'] for item in all_users) if tab == 'admin' else 0,
        transacting_customers=transacting_customers,
        saved_addresses=saved_addresses,
        q=q,
        status=status,
        gender=gender,
        sort=sort
    )


@admin_bp.route('/users/<int:user_id>/edit', methods=['GET', 'POST'])
@admin_only
def user_edit(user_id):
    user = db.get_or_404(User, user_id)
    if user.role != 'customer':
        abort(403)

    profile = db.session.get(CustomerProfile, user.id)
    if request.method == 'POST':
        name = request.form.get('display_name', '').strip()
        phone = request.form.get('phone', '').strip()
        gender = request.form.get('gender', '').strip()
        birth_text = request.form.get('birth_date', '').strip()

        if not 2 <= len(name) <= 100:
            flash('Nama harus terdiri dari 2-100 karakter.', 'danger')
            return redirect(url_for('admin.user_edit', user_id=user.id))
        if len(phone) > 25 or any(char not in '0123456789+ -()' for char in phone):
            flash('Nomor WhatsApp tidak valid.', 'danger')
            return redirect(url_for('admin.user_edit', user_id=user.id))
        if gender not in ('', 'men', 'women', 'other'):
            abort(400)

        try:
            birth_date = date.fromisoformat(birth_text) if birth_text else None
        except ValueError:
            flash('Tanggal lahir tidak valid.', 'danger')
            return redirect(url_for('admin.user_edit', user_id=user.id))

        if birth_date and (birth_date > date.today() or birth_date.year < 1900):
            flash('Tanggal lahir tidak valid.', 'danger')
            return redirect(url_for('admin.user_edit', user_id=user.id))

        if profile is None:
            profile = CustomerProfile(user_id=user.id)
            db.session.add(profile)

        profile.display_name = name
        profile.phone = phone or None
        profile.gender = gender or None
        profile.birth_date = birth_date
        user.name = name
        db.session.commit()

        log_security_event(
            action='ADMIN_CUSTOMER_UPDATED',
            status='SUCCESS',
            user_id=current_user.id,
            username=current_user.email,
            details=f'Customer ID {user.id} profile updated'
        )

        flash('Data customer berhasil diperbarui.', 'success')
        return redirect(url_for('admin.user_edit', user_id=user.id))

    account = next(item for item in _customer_rows() if item['id'] == user.id)
    customer_orders = Order.query.filter_by(user_id=user.id).order_by(Order.id.desc()).all()
    paid_orders = [order for order in customer_orders if order.payment_status == 'paid']
    order_stats = {
        'total_orders': len(customer_orders),
        'paid_orders': len(paid_orders),
        'total_spent': sum(int(order.total or 0) for order in paid_orders),
        'items_bought': sum(int(item.quantity or 0) for order in paid_orders for item in order.items)
    }

    saved = CustomerAddress.query.filter_by(user_id=user.id).first()
    saved_address = None
    if saved:
        saved_address = {
            'recipient_name': read_customer_private(saved, 'recipient_name'),
            'phone': read_customer_private(saved, 'phone'),
            'full_address': read_customer_private(saved, 'full_address'),
            'city': saved.city,
            'postal_code': saved.postal_code or ''
        }

    return render_template(
        'admin/user_edit.html',
        account=account,
        customer_orders=customer_orders,
        order_stats=order_stats,
        saved_address=saved_address,
        rupiah=_rupiah,
        format_order_date=_order_date
    )


@admin_bp.route('/users/<int:user_id>/toggle-status', methods=['POST'])
@admin_only
def user_toggle_status(user_id):
    user = db.get_or_404(User, user_id)
    if user.role != 'customer':
        abort(403)

    active = request.form.get('active')
    if active not in ('0', '1'):
        abort(400)

    previous_status = bool(user.is_active)
    user.is_active = active == '1'
    db.session.commit()

    log_security_event(
        action='ADMIN_CUSTOMER_STATUS_CHANGE',
        status='SUCCESS',
        user_id=current_user.id,
        username=current_user.email,
        details=f'Customer ID {user.id}: active {previous_status} -> {user.is_active}'
    )

    flash('Status akun pelanggan berhasil diperbarui.', 'success')
    return redirect(url_for('admin.users_index'))


def _csv_safe(value):
    text = str(value or '')
    return "'" + text if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else text


@admin_bp.route('/users/export')
@admin_only
def users_export():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID', 'Nama', 'Email', 'WhatsApp', 'Gender', 'Status Email'])

    for item in _customer_rows():
        if item['verified'] is True:
            email_status = 'Terverifikasi'
        elif item['verified'] is False:
            email_status = 'Belum terverifikasi'
        else:
            email_status = 'Verifikasi belum tersedia'

        writer.writerow([
            item['id'],
            _csv_safe(item['name']),
            _csv_safe(item['email']),
            _csv_safe(item['phone']),
            _csv_safe(item['gender']),
            email_status
        ])

    response = make_response('\ufeff' + output.getvalue())
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.headers['Content-Disposition'] = 'attachment; filename=customer_kuro.csv'
    return response


from . import order_management
from . import review_management
from . import dashboard_data
from . import shipping, access
