import contextlib
import io
import json
import os
import tempfile
import unittest

import cashback_book
from cashback_book import BookError, expected_paise, fmt, parse_date, parse_money, parse_rate


def run(db, *argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cashback_book.main(["--db", db] + list(argv))
    return code, out.getvalue(), err.getvalue()


def add_offer(db, code="PAYTM5", **over):
    args = {
        "app": "Paytm", "rate": "5", "cap": "50.00", "min_txn": "200.00",
        "valid_from": "2026-11-01", "valid_to": "2026-11-30",
    }
    args.update(over)
    argv = ["add-offer", code, "--app", args["app"], "--rate", args["rate"],
            "--cap", args["cap"], "--min-txn", args["min_txn"],
            "--valid-from", args["valid_from"], "--valid-to", args["valid_to"]]
    return run(db, *argv)


class HelpersTest(unittest.TestCase):
    def test_fmt_zero(self):
        self.assertEqual(fmt(0), "0.00")

    def test_fmt_paise(self):
        self.assertEqual(fmt(7), "0.07")

    def test_fmt_large(self):
        self.assertEqual(fmt(123456), "1234.56")

    def test_parse_date_ok(self):
        self.assertEqual(parse_date("2026-02-28").isoformat(), "2026-02-28")

    def test_parse_date_rejects_bad_format(self):
        with self.assertRaises(BookError):
            parse_date("28-02-2026")

    def test_parse_date_rejects_impossible_day(self):
        with self.assertRaises(BookError):
            parse_date("2026-02-30")

    def test_parse_money_paise(self):
        self.assertEqual(parse_money("19.99"), 1999)

    def test_parse_money_rejects_third_decimal(self):
        with self.assertRaises(BookError):
            parse_money("10.005")

    def test_parse_money_rejects_negative(self):
        with self.assertRaises(BookError):
            parse_money("-5.00")

    def test_parse_money_rejects_text(self):
        with self.assertRaises(BookError):
            parse_money("abc")

    def test_parse_rate_bounds(self):
        self.assertEqual(parse_rate("7.5"), "7.5")
        with self.assertRaises(BookError):
            parse_rate("0")
        with self.assertRaises(BookError):
            parse_rate("101")

    def test_expected_rounds_half_up(self):
        self.assertEqual(expected_paise(1999, "7.5", 100000), 150)

    def test_expected_respects_cap(self):
        self.assertEqual(expected_paise(500000, "10", 5000), 5000)


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "book.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_add_offer_creates_file(self):
        code, out, _ = add_offer(self.db)
        self.assertEqual(code, 0)
        self.assertIn("offer PAYTM5 added", out)
        self.assertTrue(os.path.exists(self.db))

    def test_add_offer_duplicate_rejected(self):
        add_offer(self.db)
        code, _, err = add_offer(self.db)
        self.assertEqual(code, 2)
        self.assertIn("error: offer PAYTM5 already exists", err)

    def test_add_offer_rejects_reversed_validity(self):
        code, _, err = add_offer(self.db, valid_from="2026-11-30", valid_to="2026-11-01")
        self.assertEqual(code, 2)
        self.assertIn("valid-to 2026-11-01 is before valid-from 2026-11-30", err)

    def test_list_offers_empty(self):
        code, out, _ = run(self.db, "list-offers", "--as-of", "2026-11-15")
        self.assertEqual(code, 0)
        self.assertIn("no offers recorded", out)

    def test_list_offers_shows_state(self):
        add_offer(self.db)
        code, out, _ = run(self.db, "list-offers", "--as-of", "2026-11-15")
        self.assertEqual(code, 0)
        self.assertIn("PAYTM5", out)
        self.assertIn("active", out)

    def test_state_upcoming_and_expired(self):
        add_offer(self.db)
        _, out_up, _ = run(self.db, "list-offers", "--as-of", "2026-10-15")
        _, out_ex, _ = run(self.db, "list-offers", "--as-of", "2026-12-15")
        self.assertIn("upcoming", out_up)
        self.assertIn("expired", out_ex)

    def test_txn_records_expected_cashback(self):
        add_offer(self.db)
        code, out, _ = run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        self.assertEqual(code, 0)
        self.assertIn("expected cashback 50.00", out)

    def test_txn_below_minimum_rejected(self):
        add_offer(self.db)
        code, _, err = run(self.db, "txn", "PAYTM5", "--amount", "100.00", "--on", "2026-11-05")
        self.assertEqual(code, 2)
        self.assertIn("error: transaction 100.00 below minimum 200.00 for offer PAYTM5", err)

    def test_txn_outside_validity_rejected(self):
        add_offer(self.db)
        code, _, err = run(self.db, "txn", "PAYTM5", "--amount", "500.00", "--on", "2026-12-05")
        self.assertEqual(code, 2)
        self.assertIn("outside validity 2026-11-01 to 2026-11-30", err)

    def test_txn_unknown_offer_rejected(self):
        code, _, err = run(self.db, "txn", "NOPE", "--amount", "500.00", "--on", "2026-11-05")
        self.assertEqual(code, 2)
        self.assertIn("error: unknown offer NOPE", err)

    def test_txn_applies_cap(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "5000.00", "--on", "2026-11-05")
        _, out, _ = run(self.db, "status", "--as-of", "2026-11-10")
        self.assertIn("50.00", out)

    def test_credit_reduces_pending(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        code, out, _ = run(self.db, "credit", "PAYTM5", "--amount", "30.00", "--on", "2026-11-20")
        self.assertEqual(code, 0)
        self.assertIn("20.00 still expected", out)

    def test_credit_above_expected_rejected(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        code, _, err = run(self.db, "credit", "PAYTM5", "--amount", "60.00", "--on", "2026-11-20")
        self.assertEqual(code, 2)
        self.assertIn("error: credit 60.00 exceeds expected cashback 50.00 for offer PAYTM5", err)

    def test_pending_lists_only_owed(self):
        add_offer(self.db)
        add_offer(self.db, code="AMAZON2", app="Amazon", rate="2", cap="100.00",
                  min_txn="500.00")
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        run(self.db, "txn", "AMAZON2", "--amount", "800.00", "--on", "2026-11-06")
        run(self.db, "credit", "AMAZON2", "--amount", "16.00", "--on", "2026-11-25")
        code, out, _ = run(self.db, "pending", "--as-of", "2026-11-26")
        self.assertEqual(code, 0)
        self.assertIn("PAYTM5", out)
        self.assertNotIn("AMAZON2          ", out)
        self.assertIn("total pending: 50.00", out)

    def test_pending_none(self):
        add_offer(self.db)
        code, out, _ = run(self.db, "pending", "--as-of", "2026-11-26")
        self.assertEqual(code, 0)
        self.assertIn("no pending cashback", out)

    def test_status_totals(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        run(self.db, "txn", "PAYTM5", "--amount", "400.00", "--on", "2026-11-06")
        run(self.db, "credit", "PAYTM5", "--amount", "20.00", "--on", "2026-11-20")
        _, out, _ = run(self.db, "status", "--as-of", "2026-11-21")
        self.assertIn("70.00", out)   # expected
        self.assertIn("20.00", out)   # credited
        self.assertIn("50.00", out)   # pending

    def test_report_per_app(self):
        add_offer(self.db)
        add_offer(self.db, code="PAYTM10", app="Paytm", rate="10", cap="20.00",
                  min_txn="100.00")
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        run(self.db, "txn", "PAYTM10", "--amount", "150.00", "--on", "2026-11-05")
        run(self.db, "credit", "PAYTM5", "--amount", "25.00", "--on", "2026-11-20")
        _, out, _ = run(self.db, "report")
        self.assertIn("Paytm", out)
        self.assertIn("65.00", out)   # expected total
        self.assertIn("38.5%", out)   # 25/65

    def test_report_empty(self):
        code, out, _ = run(self.db, "report")
        self.assertEqual(code, 0)
        self.assertIn("no offers recorded", out)

    def test_export_csv(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        code, out, _ = run(self.db, "export-csv", "--as-of", "2026-11-15")
        self.assertEqual(code, 0)
        lines = out.strip().splitlines()
        self.assertEqual(lines[0], "offer,app,rate_pct,cap,min_txn,valid_from,valid_to,state,txns,expected,credited,pending")
        self.assertIn("PAYTM5,Paytm,5,50.00,200.00,2026-11-01,2026-11-30,active,1,50.00,0.00,50.00", lines[1])

    def test_data_persists_across_runs(self):
        add_offer(self.db)
        run(self.db, "txn", "PAYTM5", "--amount", "1000.00", "--on", "2026-11-05")
        with open(self.db, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(data["offers"]["PAYTM5"]["txns"][0]["expected_paise"], 5000)

    def test_failed_write_leaves_no_temp_files(self):
        add_offer(self.db)
        code, _, _ = run(self.db, "txn", "PAYTM5", "--amount", "50.00", "--on", "2026-11-05")
        self.assertEqual(code, 2)
        leftovers = [f for f in os.listdir(self.tmp.name) if f.startswith(".cashbook-")]
        self.assertEqual(leftovers, [])

    def test_corrupt_file_rejected(self):
        with open(self.db, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        code, _, err = run(self.db, "status")
        self.assertEqual(code, 2)
        self.assertIn("error: cannot read", err)

    def test_offer_ordering_is_sorted(self):
        add_offer(self.db, code="ZZZ", app="Zeta")
        add_offer(self.db, code="AAA", app="Alpha")
        _, out, _ = run(self.db, "status", "--as-of", "2026-11-15")
        self.assertLess(out.index("AAA"), out.index("ZZZ"))


if __name__ == "__main__":
    unittest.main()
