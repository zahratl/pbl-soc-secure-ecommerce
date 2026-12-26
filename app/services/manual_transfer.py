import base64
from hashlib import sha256
from io import BytesIO

from flask import Response, abort, current_app
from PIL import Image, ImageOps

from app.services.field_crypto import decrypt_field, encrypt_field


def destination():
    bank, number, holder = (
        current_app.config[key].strip()
        for key in ('TRANSFER_BANK', 'TRANSFER_ACCOUNT', 'TRANSFER_HOLDER')
    )
    if (0 < len(bank) <= 30 and 0 < len(holder) <= 120
            and 0 < len(number) <= 40 and number.isascii() and number.isdigit()):
        return dict(bank=bank, account_number=number, holder=holder)
    return None


def normalize_proof(upload):
    limit = 5 * 1024 * 1024
    if not upload or not upload.filename.lower().endswith(('.jpg', '.jpeg', '.png')):
        raise ValueError('Pilih foto JPG atau PNG.')
    data = upload.stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Ukuran bukti maksimal 5 MB.')
    try:
        with Image.open(BytesIO(data), formats=('JPEG', 'PNG')) as image:
            if image.width * image.height > 16000000 or getattr(image, 'is_animated', False):
                raise ValueError
            image.thumbnail((2000, 2000))
            image = ImageOps.exif_transpose(image).convert('RGBA')
            clean = Image.new('RGB', image.size, 'white')
            clean.paste(image, mask=image.getchannel('A'))
            buf = BytesIO()
            clean.save(buf, format='JPEG', quality=88)
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError('Gunakan gambar JPG atau PNG yang valid, maksimal 16 megapiksel.') from exc
    return buf.getvalue()


def set_proof(transfer, data):
    transfer.proof_digest = sha256(data).hexdigest()
    transfer.proof_enc = encrypt_field(
        base64.b64encode(data).decode('ascii'), field=f'transfer.{transfer.order_id}'
    )


def proof_response(transfer):
    if not transfer.proof_enc:
        abort(404)
    content = decrypt_field(transfer.proof_enc, field=f'transfer.{transfer.order_id}')
    return Response(base64.b64decode(content), mimetype='image/jpeg', headers={
        'Cache-Control': 'private, no-store',
        'Content-Disposition': 'inline; filename="bukti.jpg"',
        'Cross-Origin-Resource-Policy': 'same-origin',
    })
