# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Names shared by the expense and custody models and their action methods."""

# The execution kind of the published approval process that governs expense claims.
KIND = 'hr_expense_claim'
# The context key that opens a claim, line, custody or custody return for writing past the plain editing gates.
# Only the action methods set it, with this object; a request cannot forge it, so a state, a decision or an
# accounting link is never written behind the lifecycle.
WRITE_CONTEXT = 'liwan_hr_expense_write'
WRITE_TOKEN = object()
# The state of a claim, custody return or custody issue that moved money: the bridge adds it to the selections.
POSTED = 'posted'
# Who reads the company's expense settings: custody managers too, since every custody route checks the custody option.
EXPENSE_CAPABILITIES = (
    'hr.expenses.submit', 'hr.expenses.approve', 'hr.expenses.post', 'hr.expenses.config', 'hr.custody.manage',
)
