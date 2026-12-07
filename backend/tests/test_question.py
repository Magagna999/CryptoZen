"""Question parsing (app code; no research libraries needed)."""
import pytest

from app.marketdata.question import parse_question


@pytest.mark.parametrize("q,expected", [
    ("Will Bitcoin reach $150,000 by December 31, 2026?", ("touch_up", 150000)),
    ("Will Bitcoin dip to $62,000 on August 3?", ("touch_down", 62000)),
    ("Will the price of Ethereum be above $2,600 on October 4?", ("above", 2600)),
    ("Bitcoin above $118K on September 5?", ("above", 118000)),
    ("Will the price of XRP be greater than $2.90 on October 27?", ("above", 2.9)),
    ("Will the price of Bitcoin be less than $98000 on May 16?", ("below", 98000)),
    ("Will Dogecoin reach $0.50 before December?", ("touch_up", 0.5)),
    ("Bitcoin Up or Down - December 6, 1:05PM-1:10PM ET", (None, None)),
    ("Will Bitcoin be between $104K and $106K on June 5?", (None, None)),
    ("Will Satoshi move any Bitcoin in 2026?", (None, None)),
])
def test_parse_question(q, expected):
    assert parse_question(q) == expected


def test_question_without_dollar_sign_is_a_price_market_not_an_event():
    from app.marketdata.question import market_kind, parse_question

    assert parse_question("Bitcoin above 60,000 on November 28, 9AM ET?") == ("above", 60000.0)
    assert parse_question("Will Bitcoin reach 120k in December?") == ("touch_up", 120000.0)
    assert market_kind({"question": "Ethereum above 2,000 on November 28, 9AM ET?", "assets": ["ETH"]}) == "price"
    assert parse_question("Will the Fed rate be above 4% in March?") == (None, None)       # a rate, not a price
    assert market_kind({"question": "Over $40M committed to the Jumper public sale?", "assets": []}) == "event"
