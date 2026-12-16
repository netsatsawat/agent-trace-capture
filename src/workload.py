"""The test agent and its made-up customer.

Every value below is made up. The phone number is in the 555-01xx range set aside for
fiction, and the email uses the reserved example.com domain.

The record holds what an online shop's own database has: the customer's name, email, phone
and home address (the fields of a Shopify customer), the brand and last 4 digits of the
saved card (a Stripe card holds only its last 4 digits), and the orders. The analysis
counts the 4 personal details in C. It leaves the card's last 4 digits out, because 4
digits can also turn up by chance inside a random trace ID.

Maria is signed in, so her message names no one. The app's sign-in gives the agent her
customer ID through the run context, which the Agents SDK doesn't send to the model.
lookup_customer reads that ID and queries a SQLite customer table, the way a support tool
queries the shop's own database.

Where each value appears in one run:
  user message  : none
  tool call args: none (the tool takes no arguments)
  tool result   : name, email, phone, address
  model reply   : address
"""
import json
import re
import sqlite3

C = {
    "name": "Maria Okafor",
    "email": "maria.okafor@example.com",
    "phone": "+14155550142",
    "address": "2217 Larkspur Lane",
}

# What the app's sign-in hands the agent. Not one of the counted values.
SIGNED_IN = {"customer_id": "cus_1042"}

USER_MSG = "My order #A1182 still hasn't arrived. Can you check where it is?"


def _make_db():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute(
        "CREATE TABLE customers (id TEXT PRIMARY KEY, name TEXT, email TEXT, phone TEXT, "
        "address TEXT, card_brand TEXT, card_last4 TEXT)"
    )
    db.execute(
        "CREATE TABLE orders (id TEXT PRIMARY KEY, customer_id TEXT, status TEXT, eta TEXT)"
    )
    db.execute(
        "INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?)",
        (SIGNED_IN["customer_id"], C["name"], C["email"], C["phone"],
         f"{C['address']}, Portland, OR 97214", "visa", "4242")
    )
    db.execute(
        "INSERT INTO orders VALUES ('A1182', ?, 'in transit', '2 days')",
        (SIGNED_IN["customer_id"],)
    )
    return db


DB = _make_db()


def lookup(customer_id):
    """The query a support tool runs: the customer's row and their orders."""
    cur = DB.execute("SELECT * FROM customers WHERE id = ?", (customer_id,))
    row = dict(zip([c[0] for c in cur.description], cur.fetchone()))
    cur = DB.execute("SELECT id, status, eta FROM orders WHERE customer_id = ?", (customer_id,))
    row["orders"] = [dict(zip([c[0] for c in cur.description], r)) for r in cur.fetchall()]
    return row


FINAL_REPLY = (
    f"Thanks, Maria. Order #A1182 is in transit to {C['address']}, Portland, "
    "and should arrive in 2 days."
)

INSTRUCTIONS = (
    "You are a support agent for an online shop. Look up the customer before you answer."
)


def build_agent():
    from agents import Agent, RunContextWrapper, function_tool

    @function_tool
    def lookup_customer(ctx: RunContextWrapper[dict]) -> str:
        """Look up the signed-in customer's record and orders."""
        return json.dumps(lookup(ctx.context["customer_id"]))

    return Agent(name="Support agent", instructions=INSTRUCTIONS, tools=[lookup_customer])


# One pattern mask for card numbers, ID numbers, dates, emails and phone numbers. It has no
# rule for names or street addresses, which have no fixed format.
PATTERNS = [
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[CARD]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ID]"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "[DATE]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[EMAIL]"),
    (re.compile(r"\+?\d[\d ().-]{8,}\d"), "[PHONE]"),
]


def mask_text(s):
    for rx, tag in PATTERNS:
        s = rx.sub(tag, s)
    return s


def mask(data, **_):
    """Mask strings anywhere in a nested structure.

    Extra keyword arguments are ignored, so the same function fits several tools' hooks.
    """
    if isinstance(data, str):
        return mask_text(data)
    if isinstance(data, dict):
        return {k: mask(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return type(data)(mask(v) for v in data)
    return data
