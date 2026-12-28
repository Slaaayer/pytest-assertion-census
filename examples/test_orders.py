"""Run with: pytest examples --census"""

import pytest

ORDERS = {1: {"status": "open", "items": []}}


def cancel(order_id):
    ORDERS[order_id]["status"] = "cancelled"
    return 200


def test_cancel_checks_the_order():
    assert cancel(1) == 200
    assert ORDERS[1]["status"] == "cancelled"


def test_order_is_there():
    assert ORDERS[1]  # found, but is it the right order?
    assert "status" in ORDERS[1]


def test_cancel_checks_nothing():
    cancel(1)  # the assert was forgotten


def test_every_item_is_valid():
    for item in ORDERS[1]["items"]:  # no items: the loop never runs
        assert item["price"] > 0


def test_unknown_order_raises():
    with pytest.raises(KeyError):
        cancel(99)
