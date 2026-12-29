from rates import after_discount
from math import fsum
import sys

prices = [12, 18, 6]
quantity = int(sys.argv[1]) if len(sys.argv) > 1 else 2
subtotal = fsum(after_discount(price, quantity) for price in prices)
tax = 0.08
total = subtotal * (1 + tax)
unrelated = 68.04
print(f"Invoice total {total:.2f}")

