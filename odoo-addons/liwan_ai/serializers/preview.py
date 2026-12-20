# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Wire shape of the confirmation sentence of a write or draft tool call."""


def dump_preview(summary):
    """The ``{summary: {ar, en}}`` answer; a method that returns another shape is a defect, not an input error."""
    if not isinstance(summary, dict) or not all(isinstance(summary.get(language), str) and summary[language] for language in ('ar', 'en')):
        msg = 'a preview method returns {ar, en}, both non-empty text'
        raise TypeError(msg)
    return {'summary': {'ar': summary['ar'], 'en': summary['en']}}
