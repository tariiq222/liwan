# 19.0.1.4.0

The settings row gains two Boolean columns, `requester_ack_mail` and `requester_reply_mail`, both with default `True`.
The ORM creates each column with its default on upgrade, so every existing company starts with both mails on (the reply
mail already existed and stays on) and no migration code is needed.
