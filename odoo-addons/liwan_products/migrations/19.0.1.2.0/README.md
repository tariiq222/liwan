# 19.0.1.2.0

A service product now carries a code on the stock column `default_code`, unique among service products that share a company or where either is shared. `pre-product-code.py` clears whitespace-only codes and renames the later holder of a duplicated code to `<code>-<product id>` before the uniqueness constraint can refuse them.
