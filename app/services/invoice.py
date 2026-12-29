"""Generate a private receipt from the paid order snapshot, never from current prices."""
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (KeepTogether, LongTable, Paragraph, SimpleDocTemplate,
                               Spacer, Table, TableStyle)

from app.services.customer_encryption_reader import read_customer_private


def make_invoice(order, format_date, rupiah):
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=42, rightMargin=42,
                            topMargin=93, bottomMargin=64, title=f'Invoice {order.order_number}',
                            author='KURO WEAR')
    ink, muted, accent = '#201F23', '#63616A', '#810100'
    w = doc.width - 12

    def text(value, *, bold=False, color=ink, size=10, right=False):
        style = ParagraphStyle('line', fontName='Helvetica-Bold' if bold else 'Helvetica',
                               fontSize=size, leading=size * 1.36, textColor=colors.HexColor(color),
                               alignment=TA_RIGHT if right else 0)
        return Paragraph(escape(' '.join(str(value).split())), style)

    def frame(canvas, doc):
        canvas.saveState()
        left, right, top = 48, A4[0]-48, A4[1]-55
        canvas.setFillColor(colors.HexColor(ink))
        canvas.setFont('Helvetica-Bold', 22)
        canvas.drawString(left, top, 'KURO')
        canvas.setFont('Helvetica-Bold', 11)
        canvas.drawRightString(right, top, 'INVOICE PEMBELIAN')
        canvas.setStrokeColor(colors.HexColor(accent))
        canvas.setLineWidth(1.5)
        canvas.line(left, top-15, right, top-15)
        canvas.setFont('Helvetica', 9)
        canvas.setFillColor(colors.HexColor(muted))
        canvas.drawString(left, 36, f'KURO WEAR   /   {order.order_number}')
        canvas.drawRightString(right, 36, f'Halaman {doc.page}')
        canvas.restoreState()

    def pair(left, right):
        return Table([[left, right]], colWidths=[w*.62, w*.38], style=[
            ('VALIGN',(0,0),(-1,-1),'TOP'), ('LEFTPADDING',(0,0),(-1,-1),0),
            ('RIGHTPADDING',(0,0),(-1,-1),0)])

    method = 'Transfer bank manual' if order.transfer else 'Midtrans'
    story = [
        pair(text(order.order_number, bold=True, size=14),
             text('LUNAS', bold=True, color='#126141', size=13, right=True)),
        pair(text(f'Dibayar {format_date(order.paid_at)}', color=muted),
             text(method, right=True, color=muted)), Spacer(1, 18),
        text('PENERIMA', size=8, color=muted, bold=True), Spacer(1, 4),
        text(read_customer_private(order, 'recipient_name'), bold=True, size=12),
        Spacer(1, 22)
    ]
    data = [[text(title, size=9, color='#FFFFFF', bold=True, right=(i>0))
             for i,title in enumerate(['Produk', 'Harga satuan', 'Jml', 'Jumlah'])]]
    for item in order.items:
        data.append([[text(item.product_name, bold=True), Spacer(1, 3),
                      text(f'{item.color_name} / {item.size}', color=muted, size=9)],
                     text(rupiah(item.unit_price), right=True), text(item.quantity, right=True),
                     text(rupiah(item.line_total), right=True, bold=True)])
    story.append(LongTable(data, colWidths=[w-265, 104, 44, 117], repeatRows=1, style=TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor(ink)), ('VALIGN',(0,0),(-1,-1),'TOP'),
        ('TOPPADDING',(0,0),(-1,-1),9), ('BOTTOMPADDING',(0,0),(-1,-1),9),
        ('LINEBELOW',(0,1),(-1,-1),.5,colors.HexColor('#DDD9D2'))
    ])))
    story.append(KeepTogether([
        Spacer(1, 14),
        pair(text('Subtotal produk'), text(rupiah(order.subtotal), right=True)),
        pair(text(f'Ongkos kirim ke {order.city}'), text(rupiah(order.shipping_cost), right=True)),
        Spacer(1, 6),
        pair(text('Total dibayar', bold=True, color=accent, size=13),
             text(rupiah(order.total), bold=True, color=accent, size=13, right=True)),
        Spacer(1, 26), text('Terima kasih telah berbelanja di KURO WEAR.', color=muted)
    ]))
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    out.seek(0)
    return out
