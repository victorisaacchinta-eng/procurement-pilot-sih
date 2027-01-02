"""Amounts in tender wording: the number next to a label is not always the money."""
from app import rulebook


def read(text, key):
    return next((r["value"] for r in rulebook.extract_rules([(1, text)]) if r["key"] == key), None)


def test_years_and_dates_before_the_amount_are_not_read_as_money():
    for period in ("for FY 2023-24:", "for FY 2024:", "for 2021-22, 2022-23 and 2023-24 shall be", "as on 31 March 2024 shall be",
                   "as on 31st March, 2024 shall be", "as on March 31, 2024 shall be", "as on 31.03.2024:", "for the year ending March 2024 is"):
        assert read(f"Average annual turnover {period} Rs 50 lakh", "min_turnover") == 5_000_000, period
    assert read("Estimated bid value as on 01/04/2024\nRs 2,50,000", "estimated_value") == 250_000


def test_a_date_with_no_amount_does_not_borrow_the_next_line():
    assert read("Average annual turnover certificate for FY 2023-24\nPerformance security Rs 90,000", "min_turnover") is None
    assert read("Average annual turnover for FY 2023-24 EMD amount Rs 40,000", "min_turnover") is None
    assert read("Average annual turnover for FY 2023-24 shall\nbe Rs 50 lakh", "min_turnover") == 5_000_000


def test_clause_numbers_and_year_counts_before_the_amount_are_stepped_over():
    for ref in ("(refer clause 2020)", "(see clause no. 4.2.1)", "as per section 5:"):
        assert read(f"EMD amount {ref} Rs 40,000", "emd_amount") == 40_000, ref
    for span in ("for the last 3 years", "of the previous 3 (three) financial years ending 31 March 2024"):
        assert read(f"Average annual turnover {span} shall be Rs 50 lakh", "min_turnover") == 5_000_000, span
    assert read("EMD amount: refer clause 2020", "emd_amount") is None


def test_plain_amounts_still_read():
    assert read("Minimum Average Annual Turnover of the bidder (For 3 Years) 50 Lakh (s)", "min_turnover") == 5_000_000
    assert read("Earnest Money Deposit (EMD) of Rs. 1,50,000/- shall be paid", "emd_amount") == 150_000
    assert read("EMD Amount 2000", "emd_amount") == 2000
    assert read("EMD Amount: Rs 2,024", "emd_amount") == 2024
    assert read("Estimated Bid Value\n2024000", "estimated_value") == 2_024_000
