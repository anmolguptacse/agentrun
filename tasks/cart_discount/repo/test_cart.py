import pytest

from cart import Cart


def make_cart():
    cart = Cart()
    cart.add("pen", 2.50, qty=4)
    cart.add("book", 15.00)
    return cart


def test_subtotal():
    assert make_cart().subtotal() == 25.00


def test_no_discount():
    assert make_cart().total() == 25.00


def test_ten_percent_off():
    assert make_cart().total(10) == 22.50


def test_invalid_discount():
    with pytest.raises(ValueError):
        make_cart().total(150)
