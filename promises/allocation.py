def allocate_amount(amount, eligible_funds, available):
    remaining = amount
    allocation = {}
    for fund, free in available.items():
        if fund not in eligible_funds or free <= 0:
            continue
        consumed = min(remaining, free)
        allocation[fund] = consumed
        remaining -= consumed
        if remaining == 0:
            return allocation
    return None
