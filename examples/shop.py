"""쇼핑몰 예제: code-lens가 찾는 의미 패턴을 골고루 담았다."""


def paid_total(orders):
    total = 0

    for order in orders:
        if order["paid"]:
            total += order["amount"]

    return total


def paid_total_short(orders):
    return sum(order["amount"] for order in orders if order["paid"])


def total_xp(rewards):
    xp = 0
    for reward in rewards:
        xp += reward
    return xp


def cart_total(cart):
    total = 0
    for item in cart:
        total = total + item["price"] * item["qty"]
    return total


def count_unpaid(orders):
    count = 0
    for order in orders:
        if not order["paid"]:
            count += 1
    return count


def expensive_items(items, limit):
    result = []
    for item in items:
        if item["price"] < limit:
            continue
        result.append(item)
    return result


def cheap_names(items):
    return [item["name"] for item in items if item["price"] < 1000]


def find_order(orders, order_id):
    for order in orders:
        if order["id"] == order_id:
            return order
    return None


def find_order_short(orders, order_id):
    return next((order for order in orders if order["id"] == order_id), None)


def has_refund(orders):
    return any(order["refunded"] for order in orders)


def checkout(cart, balance):
    """장바구니를 결제하고 남은 잔액을 돌려준다."""
    total = cart_total(cart)
    if total > balance:
        raise ValueError("잔액이 부족합니다")
    print(f"{total}원 결제 완료")
    return balance - total


def report(orders):
    """주문 현황을 한 줄로 요약한다."""
    return f"매출 {paid_total(orders)}원, 미결제 {count_unpaid(orders)}건"
