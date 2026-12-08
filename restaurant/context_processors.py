from .models import FoodItem


def cart_context(request):
    """
    Context processor to provide cart item count and summary on every page.
    Only counts currently available food items.
    """
    cart = request.session.get('cart', {})
    cart_count = 0
    cart_total = 0.0

    if cart:
        valid_ids = [int(k) for k in cart.keys() if str(k).isdigit()]
        available_ids = set(
            FoodItem.objects.filter(pk__in=valid_ids, is_available=True, stock_quantity__gt=0).values_list('pk', flat=True)
        )
        for item_id, item_data in cart.items():
            if not str(item_id).isdigit() or int(item_id) not in available_ids:
                continue
            qty = int(item_data.get('quantity', 1))
            price = float(item_data.get('price', 0.0))
            cart_count += qty
            cart_total += qty * price

    return {
        'cart_count': cart_count,
        'cart_total': round(cart_total, 2),
    }
