# cashback-book

Offline cashback terms and payout ledger. Record the actual terms of each
cashback offer you use (app, rate, cap, minimum transaction, validity
window), log the transactions you made against it, and record the cashback
that actually arrived. The book then answers: what cashback is still owed
to me, which offers expired with money unclaimed, and which apps actually
pay what they promise. The answer to "us offer ka cashback aaya ki nahi"
without digging through app notifications.

## The itch

Razorpay's [Fix My Itch](https://razorpay.com/m/fix-my-itch/) initiative
lists (Payment Issues category, itch score 81.2, verified on the live page
on 2026-12-02):

> Why do payment apps have confusing cashback terms?

That list is a curated collection of problems, not proof of demand. This
repo is one small take on one entry.

## What exists already

A dated look at the landscape (2026-12-02): consumer apps like CRED,
CashKaro, GoPaisa, CouponDunia, Mintback, DealScan and IndianCashback help
you find or earn cashback, and reward managers like pointsfly.ai track
card rewards. cashback-book is a different, smaller scope: a free,
fully-offline personal ledger where you write down the terms you actually
read and the money you were actually owed versus what arrived. It does not
find offers, scrape apps, or verify any terms for you.

## Install

Python 3.9 or newer. No dependencies, nothing to install:

```
python3 cashback_book.py --help
```

## Usage

Record an offer's terms exactly as you understood them:

```
$ python3 cashback_book.py --db demo.json add-offer PAYTM5 --app Paytm --rate 5 --cap 50.00 --min-txn 200.00 --valid-from 2026-11-01 --valid-to 2026-11-30 --note "5% back on utility bills"
offer PAYTM5 added: 5% up to 50.00 on Paytm, min txn 200.00, valid 2026-11-01 to 2026-11-30
$ python3 cashback_book.py --db demo.json add-offer GPAY2 --app GooglePay --rate 2 --cap 20.00 --min-txn 100.00 --valid-from 2026-11-01 --valid-to 2026-11-15
offer GPAY2 added: 2% up to 20.00 on GooglePay, min txn 100.00, valid 2026-11-01 to 2026-11-15
```

Log the transactions you made against each offer. The book computes the
expected cashback (rate, capped) and freezes it on the transaction:

```
$ python3 cashback_book.py --db demo.json txn PAYTM5 --amount 1000.00 --on 2026-11-05
transaction of 1000.00 on 2026-11-05 recorded for PAYTM5: expected cashback 50.00
$ python3 cashback_book.py --db demo.json txn PAYTM5 --amount 400.00 --on 2026-11-12
transaction of 400.00 on 2026-11-12 recorded for PAYTM5: expected cashback 20.00
$ python3 cashback_book.py --db demo.json txn GPAY2 --amount 800.00 --on 2026-11-08
transaction of 800.00 on 2026-11-08 recorded for GPAY2: expected cashback 16.00
```

Record what actually arrived, then ask what is still owed:

```
$ python3 cashback_book.py --db demo.json credit PAYTM5 --amount 50.00 --on 2026-11-25
credit of 50.00 on 2026-11-25 recorded for PAYTM5: 20.00 still expected
$ python3 cashback_book.py --db demo.json status --as-of 2026-11-30
all offers (as of 2026-11-30):
OFFER         APP         STATE     TXNS  EXPECTED  CREDITED  PENDING
GPAY2         GooglePay   expired   1     16.00     0.00      16.00
PAYTM5        Paytm       active    2     70.00     50.00     20.00
$ python3 cashback_book.py --db demo.json pending --as-of 2026-11-30
cashback still owed (as of 2026-11-30):
OFFER         APP         STATE     TXNS  EXPECTED  CREDITED  PENDING
GPAY2         GooglePay   expired   1     16.00     0.00      16.00
PAYTM5        Paytm       active    2     70.00     50.00     20.00
total pending: 36.00
$ python3 cashback_book.py --db demo.json report
per-app cashback fulfillment:
APP           OFFERS  EXPECTED  CREDITED  PENDING   FULFILLED
GooglePay     1       16.00     0.00      16.00     0.0%
Paytm         1       70.00     50.00     20.00     71.4%
```

`export-csv` prints the same table as CSV on stdout for a spreadsheet.

The book refuses entries that break the terms you recorded: a transaction
below the offer's minimum, a transaction dated outside the validity window,
or a credit larger than the cashback still expected all exit with an error
and change nothing.

## What it does not do

- It does not fetch offers or read your payment apps. Every term is
  entered by hand, exactly as you understood it.
- It does not verify that any offer, rate or cap is real or current.
- It does not tell you where the best cashback is. It only tracks offers
  you already used.
- Durability is limited to writing its JSON file with an atomic replace
  (tested); it is not a backup system. Keep copies of the file.

## Development

Single file, standard library only. Tests (36 of them) run with:

```
python -m unittest -v
```

CI runs the same suite on Ubuntu 24.04 and Windows, on Python 3.9 and
3.13, via `.github/workflows/tests.yml`.

## License

MIT, see [LICENSE](LICENSE).
