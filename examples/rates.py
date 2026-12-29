"""An intentionally small imported module."""
DISCOUNT = 0.125

def after_discount(price, quantity):
    gross = price * quantity
    return gross * (1 - DISCOUNT)

