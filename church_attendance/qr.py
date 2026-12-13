"""توليد كود QR (SVG) باستخدام مكتبة segno."""
import io

import segno


def qr_svg(text, scale=4, border=1):
    qr = segno.make(text, error='m', micro=False)
    buf = io.BytesIO()
    qr.save(buf, kind='svg', scale=scale, border=border, xmldecl=False, nl=False)
    return buf.getvalue().decode('utf-8')
