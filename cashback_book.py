#!/usr/bin/env python3
"""cashback-book - offline ledger for cashback offer terms and payouts.

Record the actual terms of each cashback offer you are using (app, rate,
cap, minimum transaction, validity window), log the transactions you made
against it, and record the cashback that actually arrived. The book then
answers: what cashback is still owed to me, which offers expired with
money unclaimed, and which apps actually pay what they promise.

Single file, Python 3.9+, standard library only. All data lives in one
JSON file (default: cashback.json) written with an atomic replace.
"""

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

SCHEMA_VERSION = 1
PAISE = Decimal("0.01")


class BookError(Exception):
    """A user-facing error. Printed to stderr, exit code 2."""


# ---------------------------------------------------------------- parsing

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_date(value, field="date"):
    if not _DATE_RE.match(value):
        raise BookError("invalid {} '{}' (expected YYYY-MM-DD)".format(field, value))
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        raise BookError("invalid {} '{}' (not a real calendar day)".format(field, value))


def parse_money(value, field="amount", allow_zero=False):
    try:
        dec = Decimal(value)
    except InvalidOperation:
        raise BookError("invalid {} '{}'".format(field, value))
    if dec.is_nan() or dec.is_infinite():
        raise BookError("invalid {} '{}'".format(field, value))
    if dec != dec.quantize(PAISE):
        raise BookError("{} must have at most 2 decimal places".format(field))
    if dec < 0 or (dec == 0 and not allow_zero):
        raise BookError("{} must be positive".format(field))
    return int(dec * 100)


def parse_rate(value):
    try:
        dec = Decimal(value)
    except InvalidOperation:
        raise BookError("invalid rate '{}'".format(value))
    if dec.is_nan() or dec.is_infinite() or dec <= 0 or dec > 100:
        raise BookError("rate must be greater than 0 and at most 100")
    return str(dec.normalize())


def fmt(paise):
    return "{}.{:02d}".format(paise // 100, paise % 100)


# ---------------------------------------------------------------- storage

def empty_book():
    return {"schema": SCHEMA_VERSION, "offers": {}}


def load_book(path):
    if not os.path.exists(path):
        return empty_book()
    with open(path, "r", encoding="utf-8") as fh:
        try:
            data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise BookError("cannot read {}: {}".format(path, exc))
    if not isinstance(data, dict) or "offers" not in data:
        raise BookError("cannot read {}: not a cashback-book file".format(path))
    return data


def save_book(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".cashbook-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---------------------------------------------------------------- model

def get_offer(book, code):
    try:
        return book["offers"][code]
    except KeyError:
        raise BookError("unknown offer {}".format(code))


def expected_paise(amount_paise, rate, cap_paise):
    raw = (Decimal(amount_paise) * Decimal(rate) / 100).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return min(int(raw), cap_paise)


def offer_expected(offer):
    return sum(t["expected_paise"] for t in offer["txns"])


def offer_credited(offer):
    return sum(c["amount_paise"] for c in offer["credits"])


def offer_state(offer, as_of):
    start = date.fromisoformat(offer["valid_from"])
    end = date.fromisoformat(offer["valid_to"])
    if as_of < start:
        return "upcoming"
    if as_of > end:
        return "expired"
    return "active"


# ---------------------------------------------------------------- commands

def cmd_add_offer(book, args):
    code = args.code
    if code in book["offers"]:
        raise BookError("offer {} already exists".format(code))
    start = parse_date(args.valid_from, "valid-from date")
    end = parse_date(args.valid_to, "valid-to date")
    if end < start:
        raise BookError("valid-to {} is before valid-from {}".format(args.valid_to, args.valid_from))
    book["offers"][code] = {
        "code": code,
        "app": args.app,
        "rate": parse_rate(args.rate),
        "cap_paise": parse_money(args.cap, "cap", allow_zero=True),
        "min_txn_paise": parse_money(args.min_txn, "min-txn", allow_zero=True),
        "valid_from": start.isoformat(),
        "valid_to": end.isoformat(),
        "note": args.note or "",
        "txns": [],
        "credits": [],
    }
    print("offer {} added: {}% up to {} on {}, min txn {}, valid {} to {}".format(
        code, book["offers"][code]["rate"], fmt(book["offers"][code]["cap_paise"]),
        args.app, fmt(book["offers"][code]["min_txn_paise"]),
        start.isoformat(), end.isoformat()))
    return True


def cmd_list_offers(book, args):
    as_of = parse_date(args.as_of, "as-of date") if args.as_of else date.today()
    offers = book["offers"]
    if not offers:
        print("no offers recorded")
        return False
    rows = []
    for code in sorted(offers):
        o = offers[code]
        rows.append((code, o["app"], o["rate"], fmt(o["cap_paise"]),
                     fmt(o["min_txn_paise"]), o["valid_from"], o["valid_to"],
                     offer_state(o, as_of)))
    print("OFFER".ljust(14) + "APP".ljust(12) + "RATE".ljust(8) + "CAP".ljust(10)
          + "MIN-TXN".ljust(10) + "FROM".ljust(12) + "TO".ljust(12) + "STATE")
    for r in rows:
        print(r[0].ljust(14) + r[1].ljust(12) + r[2].ljust(8) + r[3].ljust(10)
              + r[4].ljust(10) + r[5].ljust(12) + r[6].ljust(12) + r[7])
    return False


def cmd_txn(book, args):
    offer = get_offer(book, args.code)
    amount = parse_money(args.amount)
    on = parse_date(args.on, "transaction date")
    if amount < offer["min_txn_paise"]:
        raise BookError("transaction {} below minimum {} for offer {}".format(
            fmt(amount), fmt(offer["min_txn_paise"]), args.code))
    if on < date.fromisoformat(offer["valid_from"]) or on > date.fromisoformat(offer["valid_to"]):
        raise BookError("transaction date {} outside validity {} to {} for offer {}".format(
            on.isoformat(), offer["valid_from"], offer["valid_to"], args.code))
    expected = expected_paise(amount, offer["rate"], offer["cap_paise"])
    offer["txns"].append({
        "amount_paise": amount,
        "expected_paise": expected,
        "on": on.isoformat(),
        "note": args.note or "",
    })
    print("transaction of {} on {} recorded for {}: expected cashback {}".format(
        fmt(amount), on.isoformat(), args.code, fmt(expected)))
    return True


def cmd_credit(book, args):
    offer = get_offer(book, args.code)
    amount = parse_money(args.amount)
    on = parse_date(args.on, "credit date")
    outstanding = offer_expected(offer) - offer_credited(offer)
    if amount > outstanding:
        raise BookError("credit {} exceeds expected cashback {} for offer {}".format(
            fmt(amount), fmt(outstanding), args.code))
    offer["credits"].append({
        "amount_paise": amount,
        "on": on.isoformat(),
        "note": args.note or "",
    })
    left = outstanding - amount
    print("credit of {} on {} recorded for {}: {} still expected".format(
        fmt(amount), on.isoformat(), args.code, fmt(left)))
    return True


def _table(book, as_of, only_pending=False):
    rows = []
    for code in sorted(book["offers"]):
        o = book["offers"][code]
        expected = offer_expected(o)
        credited = offer_credited(o)
        pending = expected - credited
        if only_pending and pending <= 0:
            continue
        rows.append((code, o["app"], offer_state(o, as_of), str(len(o["txns"])),
                     fmt(expected), fmt(credited), fmt(pending)))
    return rows


def _print_table(rows):
    print("OFFER".ljust(14) + "APP".ljust(12) + "STATE".ljust(10) + "TXNS".ljust(6)
          + "EXPECTED".ljust(10) + "CREDITED".ljust(10) + "PENDING")
    for r in rows:
        print(r[0].ljust(14) + r[1].ljust(12) + r[2].ljust(10) + r[3].ljust(6)
              + r[4].ljust(10) + r[5].ljust(10) + r[6])


def cmd_pending(book, args):
    as_of = parse_date(args.as_of, "as-of date") if args.as_of else date.today()
    rows = _table(book, as_of, only_pending=True)
    if not rows:
        print("no pending cashback")
        return False
    print("cashback still owed (as of {}):".format(as_of.isoformat()))
    _print_table(rows)
    total = sum(int(Decimal(r[6]) * 100) for r in rows)
    print("total pending: {}".format(fmt(total)))
    return False


def cmd_status(book, args):
    as_of = parse_date(args.as_of, "as-of date") if args.as_of else date.today()
    rows = _table(book, as_of)
    if not rows:
        print("no offers recorded")
        return False
    print("all offers (as of {}):".format(as_of.isoformat()))
    _print_table(rows)
    return False


def cmd_report(book, args):
    per_app = {}
    for code in sorted(book["offers"]):
        o = book["offers"][code]
        slot = per_app.setdefault(o["app"], [0, 0, 0])
        slot[0] += 1
        slot[1] += offer_expected(o)
        slot[2] += offer_credited(o)
    if not per_app:
        print("no offers recorded")
        return False
    print("per-app cashback fulfillment:")
    print("APP".ljust(14) + "OFFERS".ljust(8) + "EXPECTED".ljust(10)
          + "CREDITED".ljust(10) + "PENDING".ljust(10) + "FULFILLED")
    for app in sorted(per_app):
        count, expected, credited = per_app[app]
        pending = expected - credited
        pct = "-" if expected == 0 else "{:.1f}%".format(credited * 100.0 / expected)
        print(app.ljust(14) + str(count).ljust(8) + fmt(expected).ljust(10)
              + fmt(credited).ljust(10) + fmt(pending).ljust(10) + pct)
    return False


def cmd_export_csv(book, args):
    as_of = parse_date(args.as_of, "as-of date") if args.as_of else date.today()
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(["offer", "app", "rate_pct", "cap", "min_txn", "valid_from",
                     "valid_to", "state", "txns", "expected", "credited", "pending"])
    for code in sorted(book["offers"]):
        o = book["offers"][code]
        expected = offer_expected(o)
        credited = offer_credited(o)
        writer.writerow([code, o["app"], o["rate"], fmt(o["cap_paise"]),
                         fmt(o["min_txn_paise"]), o["valid_from"], o["valid_to"],
                         offer_state(o, as_of), len(o["txns"]), fmt(expected),
                         fmt(credited), fmt(expected - credited)])
    return False


# ---------------------------------------------------------------- cli

def build_parser():
    parser = argparse.ArgumentParser(
        prog="cashback_book.py",
        description="Offline ledger for cashback offer terms and payouts.")
    parser.add_argument("--db", default="cashback.json",
                        help="ledger file (default: cashback.json)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add-offer", help="record a cashback offer's terms")
    p.add_argument("code", help="short code you give the offer, e.g. PHONEPE5")
    p.add_argument("--app", required=True, help="payment app or merchant running the offer")
    p.add_argument("--rate", required=True, help="cashback rate in percent, e.g. 5 or 7.5")
    p.add_argument("--cap", required=True, help="maximum cashback per transaction, in rupees")
    p.add_argument("--min-txn", required=True, help="minimum transaction amount, in rupees")
    p.add_argument("--valid-from", required=True, help="first valid day, YYYY-MM-DD")
    p.add_argument("--valid-to", required=True, help="last valid day, YYYY-MM-DD")
    p.add_argument("--note", help="free-text note, e.g. the terms you read")
    p.set_defaults(func=cmd_add_offer)

    p = sub.add_parser("list-offers", help="list every offer and its state")
    p.add_argument("--as-of", help="evaluate states on this date, YYYY-MM-DD")
    p.set_defaults(func=cmd_list_offers)

    p = sub.add_parser("txn", help="record a qualifying transaction against an offer")
    p.add_argument("code")
    p.add_argument("--amount", required=True, help="transaction amount in rupees")
    p.add_argument("--on", required=True, help="transaction date, YYYY-MM-DD")
    p.add_argument("--note")
    p.set_defaults(func=cmd_txn)

    p = sub.add_parser("credit", help="record cashback actually received for an offer")
    p.add_argument("code")
    p.add_argument("--amount", required=True, help="credited amount in rupees")
    p.add_argument("--on", required=True, help="credit date, YYYY-MM-DD")
    p.add_argument("--note")
    p.set_defaults(func=cmd_credit)

    p = sub.add_parser("pending", help="what cashback is still owed")
    p.add_argument("--as-of", help="evaluate states on this date, YYYY-MM-DD")
    p.set_defaults(func=cmd_pending)

    p = sub.add_parser("status", help="all offers with expected, credited and pending totals")
    p.add_argument("--as-of", help="evaluate states on this date, YYYY-MM-DD")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("report", help="per-app fulfillment: promised vs received")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("export-csv", help="print all offers as CSV on stdout")
    p.add_argument("--as-of", help="evaluate states on this date, YYYY-MM-DD")
    p.set_defaults(func=cmd_export_csv)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        book = load_book(args.db)
        changed = args.func(book, args)
        if changed:
            save_book(args.db, book)
    except BookError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    except OSError as exc:
        print("error: {}".format(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
