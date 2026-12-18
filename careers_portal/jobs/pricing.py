
from decimal import Decimal

PRICING_PLANS = {
    "basic": {
        "name": "Basic",
        "price": Decimal("499.00"),
        "job_credits": 1,
    },
    "standard": {
        "name": "Standard",
        "price": Decimal("1999.00"),
        "job_credits": 5,
    },
    "premium": {
        "name": "Premium",
        "price": Decimal("3499.00"),
        "job_credits": 10,
    },
}

GST_RATE = Decimal("0.18")


def calculate_price(plan_id):
    if plan_id not in PRICING_PLANS:
        raise ValueError("Invalid pricing plan selected.")
    plan = PRICING_PLANS[plan_id]

    base_price = plan["price"]
    gst_amount = (base_price * GST_RATE).quantize(Decimal("0.01"))
    total_price = base_price + gst_amount

    return {
        "plan_name": plan["name"],
        "base_price": base_price,
        "job_credits": plan["job_credits"],
        "gst_amount": gst_amount,
        "total_price": total_price,
    }
