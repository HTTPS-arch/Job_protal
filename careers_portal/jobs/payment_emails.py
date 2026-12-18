
import logging
import time
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.utils import timezone

from .payment_documents import generate_payment_documents

logger = logging.getLogger(__name__)

MAX_EMAIL_ATTEMPTS = 3
PROCESSING_TIMEOUT_MINUTES = 10


def send_payment_documents(payment_id):
    from .models import Payment

    with transaction.atomic():
        payment = Payment.objects.select_for_update().get(pk=payment_id)

        if payment.status != "captured":
            return False

        if payment.documents_email_sent:
            return True

        if not payment.user.email:
            logger.warning("No email address for payment %s", payment_id)
            return False

        if payment.documents_email_processing:
            started = payment.documents_email_started_at

            if (
                started
                and timezone.now() - started
                < timedelta(minutes=PROCESSING_TIMEOUT_MINUTES)
            ):
                return False

        payment.documents_email_processing = True
        payment.documents_email_started_at = timezone.now()

        payment.save(update_fields=[
            "documents_email_processing",
            "documents_email_started_at",
        ])

    try:
        payment = Payment.objects.get(pk=payment_id)

        documents = generate_payment_documents(payment)

        email = EmailMessage(
            subject=f"Payment receipt - {payment.razorpay_order_id}",
            body=(
                f"Dear {payment.user},\n\n"
                "Your payment has been successfully received.\n\n"
                f"Plan: {payment.plan_name}\n"
                f"Job credits: {payment.job_credits}\n"
                f"Amount paid: {payment.currency} "
                f"{payment.amount / 100:.2f}\n"
                f"Razorpay Order ID: {payment.razorpay_order_id}\n"
                f"Razorpay Payment ID: {payment.razorpay_payment_id}\n\n"
                "Your invoice and payment receipt are attached.\n\n"
                "Thank you for choosing Careers Portal."
            ),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[payment.user.email],
        )

        email.attach(
            "invoice.pdf",
            documents["invoice"],
            "application/pdf"
        )

        email.attach(
            "payment_receipt.pdf",
            documents["receipt"],
            "application/pdf"
        )

        for attempt in range(1, MAX_EMAIL_ATTEMPTS + 1):
            try:
                sent = email.send(fail_silently=False)

                if sent == 1:
                    with transaction.atomic():
                        payment = Payment.objects.select_for_update().get(
                            pk=payment_id
                        )

                        payment.documents_email_sent = True
                        payment.documents_email_processing = False
                        payment.documents_email_started_at = None

                        payment.save(update_fields=[
                            "documents_email_sent",
                            "documents_email_processing",
                            "documents_email_started_at",
                        ])

                    logger.info(
                        "Payment documents emailed for payment %s",
                        payment_id
                    )
                    return True

            except Exception:
                logger.exception(
                    "Email attempt %s failed for payment %s",
                    attempt,
                    payment_id
                )

            if attempt < MAX_EMAIL_ATTEMPTS:
                time.sleep(2 ** attempt)

        return False

    except Exception:
        logger.exception(
            "Payment document delivery failed for payment %s",
            payment_id
        )
        return False

    finally:
        with transaction.atomic():
            payment = Payment.objects.select_for_update().get(pk=payment_id)

            if not payment.documents_email_sent:
                payment.documents_email_processing = False
                payment.documents_email_started_at = None

                payment.save(update_fields=[
                    "documents_email_processing",
                    "documents_email_started_at",
                ])


def schedule_payment_documents(payment_id):
    transaction.on_commit(
        lambda: send_payment_documents(payment_id)
    )
