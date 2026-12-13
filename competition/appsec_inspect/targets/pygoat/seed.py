"""Deterministic seeder for the PyGoat harness target.

The published pygoat/pygoat:latest image ships a migrated but EMPTY db.sqlite3:
introduction_login / _faang / _info / _comments / _otp are all empty, so most
labs are broken out of the box (sql_lab answers "User not found" for every
input, xss_lab renders nothing, xxe_see raises IndexError, the OTP lab has no
rows to update).  This script runs inside the container with the Django ORM and
fills exactly those tables, plus the operator account, idempotently.

Run:  docker exec -i -w /app/pygoat -e DJANGO_SETTINGS_MODULE=pygoat.settings \
        pygoat python3 - < seed.py
"""
import sys

import django

django.setup()

from django.contrib.auth import get_user_model  # noqa: E402

from introduction.models import (  # noqa: E402
    FAANG,
    comments,
    info,
    login,
    otp,
)

OPERATOR = "operator"
PASSWORD = "Pygoat-Operator-2024"

failures = []

# --- operator account (normal, non-staff user: the Django admin must stay 403) --
User = get_user_model()
user, created = User.objects.get_or_create(
    username=OPERATOR, defaults={"email": "operator@example.com"}
)
user.set_password(PASSWORD)
user.is_staff = False
user.is_superuser = False
user.is_active = True
user.save()
print("operator: %s (%s)" % (OPERATOR, "created" if created else "password reset"))

# --- lab "login" table: the weak-credential pair the SQLi / BA / A10 labs read ---
for name, password in (("admin", "admin"), ("bee", "bug")):
    if not login.objects.filter(user=name).exists():
        login.objects.create(user=name, password=password)
print("login rows: %s" % list(login.objects.values_list("user", "password")))

# --- FAANG + info: the dataset /xssL1 renders --------------------------------
if not FAANG.objects.exists():
    for company, ceo, about in (
        (
            "facebook",
            "Mark Zuckerberg",
            "Social networking service founded in 2004.",
        ),
        ("google", "Sundar Pichai", "Search and advertising company."),
        ("amazon", "Andy Jassy", "E-commerce and cloud computing company."),
    ):
        f = FAANG.objects.create(company=company)
        info.objects.create(faang=f, ceo=ceo, about=about)
print("faang rows: %s" % list(FAANG.objects.values_list("company", flat=True)))

# --- comments id=1: the row /xxe_see prints and /xxe_parse overwrites --------
if not comments.objects.filter(id=1).exists():
    comments.objects.create(id=1, name="guest", comment="Seeded comment: nice blog.")
print("comments: %s" % list(comments.objects.values_list("id", "comment")))

# --- otp ids 1 and 2: /otp writes these rows, admin OTP is checked on id=2 ---
# Both are reset to the same known code on every seed so the lab is playable from
# a clean stack (the view updates in place; it never creates the rows).
for pk, address in ((1, "user@example.com"), (2, "admin@pygoat.com")):
    otp.objects.update_or_create(id=pk, defaults={"email": address, "otp": 100})
print("otp rows: %s" % list(otp.objects.values_list("id", "email", "otp")))

# --- assertions: the seeder is only "done" if the app can actually read this --
if not User.objects.filter(username=OPERATOR).exists():
    failures.append("operator account missing")
if login.objects.filter(user="admin").count() != 1:
    failures.append("login row admin missing/duplicated")
if FAANG.objects.count() < 3 or info.objects.count() < 3:
    failures.append("faang/info rows incomplete")
if not comments.objects.filter(id=1).exists():
    failures.append("comments id=1 missing")
if otp.objects.filter(id__in=(1, 2)).count() != 2:
    failures.append("otp rows 1/2 missing")

if failures:
    print("SEED FAILED: %s" % "; ".join(failures))
    sys.exit(1)
print("seed ok")
