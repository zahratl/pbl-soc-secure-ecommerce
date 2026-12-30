"""Daftar tetap. Nomor resi tidak dikirim ke pihak ketiga secara otomatis."""
TRACKING = {
    'JNE Express Reguler': 'https://www.jne.co.id/tracking-package',
    'J&T Express': 'https://jet.co.id/track',
    'Pos Indonesia': 'https://www.posindonesia.co.id/id/tracking',
    'Anteraja': 'https://anteraja.id/tracking',
    'SiCepat': 'https://www.sicepat.com/',
}


def tracking_url(shipment):
    if not shipment or not shipment.tracking_number or shipment.tracking_number.startswith('KW-INT-'):
        return None
    return TRACKING.get(shipment.courier)
