import io
from PyPDF2 import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
import segno
from PIL import Image

def make_qr_image(payload, scale=4):
    qr = segno.make(payload)
    buf = io.BytesIO()
    qr.save(buf, kind='png', scale=scale)
    buf.seek(0)
    return Image.open(buf)

def overlay_qr_on_pdf(input_pdf_bytes, qr_pil_image, x=450, y=50, size=120):
    # input_pdf_bytes: bytes of original PDF, returns bytes of merged PDF
    packet = io.BytesIO()
    c = canvas.Canvas(packet, pagesize=letter)
    qr_io = io.BytesIO()
    qr_pil_image.save(qr_io, format="PNG")
    qr_io.seek(0)
    c.drawImage(qr_io, x, y, width=size, height=size, mask='auto')
    c.save()
    packet.seek(0)

    original = PdfReader(io.BytesIO(input_pdf_bytes))
    overlay = PdfReader(packet)
    writer = PdfWriter()
    # merge first page with overlay; for other pages just copy
    page0 = original.pages[0]
    page0.merge_page(overlay.pages[0])
    writer.add_page(page0)
    for p in original.pages[1:]:
        writer.add_page(p)
    out_buf = io.BytesIO()
    writer.write(out_buf)
    return out_buf.getvalue()