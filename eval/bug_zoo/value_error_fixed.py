"""Demonstrate validated integer conversion."""

try:
    print(int("not-a-number"))
except ValueError:
    print("Invalid number")
