
from io import BytesIO
from decimal import Decimal

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
    HRFlowable,
)

from django.core.files.base import ContentFile


COMPANY_NAME = "Careers Portal"
COMPANY_TAGLINE = "Professional Recruitment Platform"


def generate_pdf(payment, document_type):
    """
    Generate an invoice or receipt PDF for a confirmed payment.

    Returns a Django ContentFile.
    """

    if payment.status != "captured":
        raise ValueError(
            "Documents can only be generated for captured payments."
        )

    if document_type not in ("invoice", "receipt"):
        raise ValueError("Invalid document type.")

    buffer = BytesIO()

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=20 * mm,
        leftMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )

    styles = getSampleStyleSheet()

    styles.add(ParagraphStyle(
        name="CompanyTitle",
        parent=styles["Title"],
        fontSize=23,
        textColor=colors.HexColor("#17365D"),
        alignment=TA_LEFT,
        spaceAfter=5,
    ))

    styles.add(ParagraphStyle(
        name="DocumentTitle",
        parent=styles["Heading1"],
        fontSize=17,
        alignment=TA_CENTER,
        textColor=colors.HexColor("#17365D"),
        spaceAfter=15,
    ))

    styles.add(ParagraphStyle(
        name="SmallText",
        parent=styles["Normal"],
        fontSize=9,
        leading=13,
    ))

    elements = []

    # Company heading
    elements.append(
        Paragraph(COMPANY_NAME, styles["CompanyTitle"])
    )

    elements.append(
        Paragraph(COMPANY_TAGLINE, styles["SmallText"])
    )

    elements.append(Spacer(1, 12))

    elements.append(
        HRFlowable(
            width="100%",
            thickness=1,
            color=colors.HexColor("#17365D")
        )
    )

    elements.append(Spacer(1, 18))

    title = (
        "TAX INVOICE"
        if document_type == "invoice"
        else "PAYMENT RECEIPT"
    )

    elements.append(
        Paragraph(title, styles["DocumentTitle"])
    )

    # Payment details
    amount = Decimal(payment.amount) / Decimal("100")
    gst_rate = Decimal("18")

    if document_type == "invoice":
        taxable_amount = (
            amount / (Decimal("1") + gst_rate / Decimal("100"))
        )
        gst_amount = amount - taxable_amount

        amount_rows = [
            ["Description", "Amount (INR)"],
            [payment.plan_name, f"Rs. {taxable_amount:.2f}"],
            ["GST (18%)", f"Rs. {gst_amount:.2f}"],
            ["Total Amount", f"Rs. {amount:.2f}"],
        ]
    else:
        amount_rows = [
            ["Description", "Details"],
            ["Plan", payment.plan_name],
            ["Job Credits", str(payment.job_credits)],
            ["Amount Paid", f"Rs. {amount:.2f}"],
            ["Payment Status", "SUCCESSFUL"],
        ]

    customer_email = payment.user.email or "Not available"

    payment_info = [
        ["Document Date", payment.updated_at.strftime("%d-%m-%Y")],
        ["Customer", str(payment.user)],
        ["Customer Email", customer_email],
        ["Order ID", payment.razorpay_order_id],
        [
            "Payment ID",
            payment.razorpay_payment_id or "Not available"
        ],
        ["Currency", payment.currency],
    ]

    info_table = Table(
        payment_info,
        colWidths=[42 * mm, 115 * mm],
    )

    info_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EAF0F6")),
        ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#263238")),
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))

    elements.append(info_table)
    elements.append(Spacer(1, 20))

    amount_table = Table(
        amount_rows,
        colWidths=[90 * mm, 67 * mm],
    )

    amount_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#17365D")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.lightgrey),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EAF0F6")),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
    ]))

    elements.append(amount_table)
    elements.append(Spacer(1, 25))

    elements.append(
        Paragraph(
            "Thank you for choosing Careers Portal.",
            styles["Normal"]
        )
    )

    elements.append(Spacer(1, 8))

    elements.append(
        Paragraph(
            "This is a computer-generated document.",
            styles["SmallText"]
        )
    )

    doc.build(elements)

    buffer.seek(0)

    filename = (
        f"{document_type}_{payment.id}_"
        f"{payment.razorpay_order_id}.pdf"
    )

    return ContentFile(buffer.getvalue(), name=filename)



def generate_payment_documents(payment):
    """
    Generate invoice and receipt PDFs.
    Return PDF bytes for email attachments.
    """
    if payment.status != "captured":
        raise ValueError(
            "Cannot generate documents for an unconfirmed payment."
        )

    documents = {}

    for document_type, field_name in [
        ("invoice", "invoice_file"),
        ("receipt", "receipt_file"),
    ]:
        pdf_file = generate_pdf(payment, document_type)

        # Read bytes before saving, because storage may consume the stream.
        pdf_bytes = pdf_file.read()
        documents[document_type] = pdf_bytes

        document_field = getattr(payment, field_name)

        # Save only when the document does not already exist.
        if not document_field:
            document_field.save(
                pdf_file.name,
                ContentFile(pdf_bytes),
                save=False,
            )

    payment.save(update_fields=[
        "invoice_file",
        "receipt_file",
    ])

    return documents