"""Demonstrate a safe dictionary lookup."""

payload = {"title": "Example"}
print(payload.get("name", "Unknown"))
