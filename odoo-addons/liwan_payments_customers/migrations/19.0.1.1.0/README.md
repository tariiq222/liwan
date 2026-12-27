# 19.0.1.1.0

New nullable `sale.order.liwan_signer_id`: the contact whose signature an order carries after that contact left the customer
that keeps the order. The ORM adds the column and its index. Existing orders need no data: no released version moved one.
